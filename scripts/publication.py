"""Publication validation, Markdown export, and two-step Pandoc/Typst build."""
from pathlib import Path
import re
import shutil
from urllib.parse import unquote, urlsplit

from citations import check_target, matches
from common import (check_evidence_source, current_agreement, execute, fingerprint, inside,
                    interval, lines, operation, read, relative, sha, source, version, write)
from markdown_links import MARKER, block_links, links, parsed_links, replace_links, visible
from pdf_links import inspect_pdf, portable_target


def content_inputs(root):
    root = Path(root)
    manifest = root / "content" / "manifest.json"
    data = read(manifest)
    run = read(root / "run.json")
    modern = run.get("schema_version", 1) >= 2
    paths = [manifest, root / "sources.json", root / "review" / "coverage.json", inside(root, data["manuscript"])]
    paths += [inside(root, topic["path"]) for topic in data["topics"]]
    paths += [inside(root, p) for p in data.get("evidence", [])]
    paths += [p for p in (root / "review").rglob("*") if p.is_file() and p not in paths]
    # Every local link is a dependency, including images. Follow only existing files.
    for path in list(paths):
        if path.suffix == ".md":
            for match in links(path.read_text(encoding="utf-8")):
                target = match.group(2).strip("<>")
                if not urlsplit(target).scheme and not target.startswith("#"):
                    dependency = (path.parent / unquote(target.split("#", 1)[0])).resolve()
                    if dependency.is_file() and dependency not in paths:
                        paths.append(dependency)
    # Keep sidecars tied to the same content revision as transcripts and figures.
    sources = {s["id"]: s for s in read(root / "sources.json")}
    for path in list(paths):
        if not path.is_relative_to(root / "evidence"):
            continue
        if path.name == "segments.jsonl":
            sidecar = path.with_name("index.json")
        elif path.suffix.lower() == ".png":
            sidecar = path.with_name(path.stem.removesuffix("-read") + ".json")
        elif path.suffix.lower() == ".json":
            sidecar = path
        else:
            continue
        if sidecar.exists():
            info = check_evidence_source(sidecar, sources)
            if modern and (path.name in ("segments.jsonl", "document.json")
                           or (path.suffix == ".png" and path.parent.name in ("frames", "crops"))):
                if not isinstance(info, dict) or not info.get("source_sha256"):
                    raise ValueError(f"Missing evidence provenance: {sidecar}")
                if path.name == "segments.jsonl" and info.get("source") != run["video"]:
                    raise ValueError(f"Transcript from another recording: {sidecar}")
            if modern and isinstance(info, dict) and info.get("original_sha256"):
                original = inside(root, info["original"])
                if sha(original) != info["original_sha256"]:
                    raise ValueError(f"Original frame changed: {original}")
                if info.get("path") and info.get("sha256") and sha(inside(root, info["path"])) != info["sha256"]:
                    raise ValueError(f"Derived image changed: {sidecar}")
            if sidecar not in paths:
                paths.append(sidecar)
        elif modern and (path.name == "segments.jsonl" or path.parent.name in ("frames", "crops")):
            raise ValueError(f"Missing evidence index: {sidecar}")
    inputs = {relative(root, p): sha(p) for p in paths}
    inputs["agreement"] = fingerprint(run.get("agreement"))
    inputs["run_settings"] = fingerprint({"scope": run["scope"], "language": run["language"]})
    return data, inputs


def validate(root):
    root = Path(root).resolve()
    errors, warnings = [], []
    run = read(root / "run.json")
    sources = {s["id"]: s for s in read(root / "sources.json")}
    for source_id in sources:
        try:
            source(root, source_id)
        except (ValueError, OSError) as exc:
            errors.append(str(exc))
    modern = run.get("schema_version", 1) >= 2
    recording = sources.get(run["video"])
    if not recording or run["scope"][1] > recording["duration"] + 0.05:
        errors.append("Recording missing or shorter than the agreed range")
    elif modern and not current_agreement(run, recording):
        errors.append("Confirm the structure and media choice for this recording revision, language and range")
    if not run.get("agreement", {}).get("response"):
        errors.append("Record the user's actual structure confirmation in run.json: agreement.response")
    try:
        data, inputs = content_inputs(root)
    except (KeyError, OSError, ValueError) as exc:
        return {"passed": False, "errors": errors + [str(exc)], "warnings": warnings}
    if not data.get("language") or data["language"] != run.get("language"):
        errors.append("Content language must match the agreed result language")
    if modern and not data.get("evidence"):
        errors.append("List the evidence used to author this digest")
    for name in data.get("evidence", []):
        if Path(name).name == "document.json":
            doc = read(inside(root, name))
            if isinstance(doc, dict) and doc.get("source") in sources:
                sources[doc["source"]]["counts"] = doc.get("counts", {})
    manuscript = inside(root, data["manuscript"])
    manuscript_text = manuscript.read_text(encoding="utf-8")
    pdf_blocks = MARKER.findall(visible(manuscript_text))
    all_blocks = []
    ids = set()
    texts = [(manuscript, manuscript_text)]
    for topic in data["topics"]:
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", topic["id"]) or topic["id"] in ids:
            errors.append(f"Invalid or duplicate topic ID: {topic['id']}")
        ids.add(topic["id"])
        keywords = topic.get("keywords", [])
        if (not isinstance(keywords, list) or not all(isinstance(k, str) and k.strip() for k in keywords)
                or (modern and not keywords)):
            errors.append(f"Provide a list of search terms for topic {topic['id']}")
        if modern and (not topic.get("summary", "").strip() or topic["summary"].strip() == topic["title"].strip()):
            errors.append(f"Write a retrieval summary for topic {topic['id']}")
        path = inside(root, topic["path"])
        text = path.read_text(encoding="utf-8")
        texts.append((path, text))
        marked = MARKER.findall(visible(text))
        declared = [b["id"] for b in topic["blocks"]]
        if sorted(marked) != sorted(declared):
            errors.append(f"Block markers differ from manifest in {topic['id']}")
        for block in topic["blocks"]:
            all_blocks.append(block["id"])
            if not block.get("sources"):
                errors.append(f"No source for block {block['id']}")
            for ref in block.get("sources", []):
                item = sources.get(ref.get("source"))
                if item is None:
                    errors.append(f"Unknown source in {block['id']}: {ref}")
                    continue
                if "start" in ref or "end" in ref:
                    try:
                        if ref["source"] != run["video"]:
                            raise ValueError("A time range needs the recording")
                        interval(ref["start"], ref["end"], *run["scope"])
                        if ref["start"] >= run["scope"][1] or ref["end"] > run["scope"][1]:
                            raise ValueError("Reference outside the agreed excerpt")
                    except (ValueError, KeyError) as exc:
                        errors.append(f"Bad source interval in {block['id']}: {exc}")
                elif not ref.get("locator"):
                    errors.append(f"Missing source locator in {block['id']}")
                else:
                    for key in ("page", "slide", "paragraph", "line", "table"):
                        if key in ref["locator"] and (not isinstance(ref["locator"][key], int) or ref["locator"][key] < 1):
                            errors.append(f"Invalid one-based {key} locator in {block['id']}")
    if not all_blocks or len(all_blocks) != len(set(all_blocks)):
        errors.append("Content blocks must be nonempty and have unique IDs")
    if sorted(pdf_blocks) != sorted(all_blocks):
        errors.append("PDF manuscript must include each declared content block once")
    for path, text in texts:
        for ident, targets in block_links(text).items():
            expected = next((b for t in data["topics"] for b in t["blocks"] if b["id"] == ident), {})
            for ref in expected.get("sources", []):
                if not any(matches(ref, target) for target in targets):
                    errors.append(f"Block {ident} needs a rendered source link for {ref} in {relative(root, path)} (code is not a link)")
        for match in links(text):
            target = match.group(2).strip("<>")
            if target.startswith("source:"):
                try:
                    check_target(target, match.group(1), sources, run)
                except (ValueError, KeyError) as exc:
                    errors.append(f"{relative(root, path)}: {exc}")
            elif urlsplit(target).scheme:
                if match.group(1).startswith("!"):
                    errors.append(f"Freeze remote images locally before publication: {target}")
            elif not target.startswith("#"):
                local = (path.parent / unquote(target.split("#", 1)[0])).resolve()
                try:
                    local.relative_to(root)
                except ValueError:
                    errors.append(f"Use source: links for external originals: {target}")
                if not local.is_file():
                    errors.append(f"Missing linked file in {relative(root, path)}: {target}")
        if re.search(r"^\s*\[[^\]]+\]:", visible(text), flags=re.M):
            errors.append(f"Use inline Markdown links for export: {relative(root, path)}")
    try:
        coverage = read(root / "review" / "coverage.json")
        cursor = run["scope"][0]
        mentioned = set()
        has_gap = False
        for item in sorted(coverage, key=lambda x: x["start"]):
            interval(item["start"], item["end"], *run["scope"])
            if item["start"] > cursor + 0.05:
                errors.append(f"Unaccounted interval at {cursor}")
            cursor = max(cursor, item["end"])
            if item["kind"] not in ("content", "repeat", "silence", "gap"):
                errors.append("Invalid coverage kind")
            if item["kind"] in ("content", "repeat") and (not item.get("blocks") or
                    any(b not in all_blocks for b in item["blocks"])):
                errors.append(f"Unlinked content interval: {item}")
            if item["end"] <= item["start"] or item["end"] > run["scope"][1] + .05:
                errors.append(f"Empty or invalid coverage interval: {item}")
            if item["kind"] in ("content", "repeat"):
                mentioned.update(item.get("blocks", []))
            if item["kind"] == "gap":
                has_gap = True
                warnings.append(f"Unresolved gap: {item['start']}-{item['end']}: {item.get('note', '')}")
                if not item.get("note") or not data.get("limitations"):
                    errors.append("A coverage gap needs a note and visible publication limitations")
        timed = {b["id"] for topic in data["topics"] for b in topic["blocks"]
                 if any(r.get("source") == run["video"] for r in b.get("sources", []))}
        missing = timed - mentioned
        if missing:
            # Old gap-only drafts may preserve partial information without claiming coverage.
            destination = warnings if not modern and has_gap and not mentioned else errors
            destination.append(f"Recording blocks missing from coverage: {sorted(missing)}")
        if modern:
            for topic in data["topics"]:
                for block in topic["blocks"]:
                    spans = [row for row in coverage if row["kind"] in ("content", "repeat")
                             and block["id"] in row.get("blocks", [])]
                    for ref in block.get("sources", []):
                        if ref.get("source") == run["video"] and "start" in ref and "end" in ref:
                            if not any((row["start"] <= ref["start"] or row["start"] < ref["end"])
                                       and row["end"] > ref["start"]
                                       for row in spans):
                                errors.append(f"Coverage misses {block['id']} at {ref['start']}-{ref['end']}")
        if cursor < run["scope"][1] - 0.05:
            errors.append(f"Unaccounted interval at {cursor}")
    except (ValueError, KeyError, TypeError) as exc:
        errors.append(f"Invalid coverage: {exc}")
    for path in [inside(root, p) for p in data.get("evidence", []) if p.endswith("segments.jsonl")]:
        previous = -1
        for segment in lines(path):
            try:
                if segment.get("source") != run["video"]:
                    errors.append(f"Unknown transcript source in {path.name}")
                interval(segment["start"], segment["end"], *run["scope"])
                if segment["start"] < previous:
                    errors.append(f"Backward ASR start in {path.name}")
                previous = segment["start"]
            except (KeyError, ValueError) as exc:
                errors.append(str(exc))
    return {"passed": not errors, "errors": errors, "warnings": warnings,
            "content_revision": fingerprint(inputs), "inputs": inputs}


def build(root, pandoc="pandoc", typst="typst", font="Arial", size=11):
    root = Path(root).resolve()
    report = validate(root)
    write(root / "checks" / "structure.json", report)
    if not report["passed"]:
        raise ValueError("Content validation failed; see checks/structure.json")
    data, inputs = content_inputs(root)
    if not 6 <= size <= 40:
        raise ValueError("Font size must be between 6 and 40 points")
    sources = {s["id"]: s for s in read(root / "sources.json")}
    folder = root / "output"
    params = {"pandoc": pandoc, "typst": typst, "font": font, "size": size, "pdf_link_policy": 1,
              "versions": {"pandoc": version(pandoc), "typst": version(typst)},
              "profile_sha256": {name: sha(Path(__file__).resolve().parents[1] / ("assets/"+name))
                                  for name in ("reading.typ", "reading.yaml", "reading.lua")}}
    def action():
        previous = read(folder / "build.json").get("files", {}) if (folder / "build.json").exists() else {}
        folder.mkdir(parents=True, exist_ok=True)
        topics_dir = folder / "topics"
        topics_dir.mkdir(exist_ok=True)
        expected_blocks = {b["id"]: b for topic in data["topics"] for b in topic["blocks"]}
        for i, path in enumerate([inside(root, data["manuscript"])] + [inside(root, t["path"]) for t in data["topics"]]):
            _, parsed = parsed_links(path, pandoc, root / f"checks/links-input-{i}.log")
            for ident in MARKER.findall(visible(path.read_text(encoding="utf-8"))):
                for ref in expected_blocks[ident]["sources"]:
                    if not any(matches(ref, t) for t in parsed.get(ident, [])):
                        raise ValueError(f"Pandoc found no matching source link for {ident}/{ref} in {path.name}")
        assets = folder / "assets"
        assets.mkdir(exist_ok=True)
        files = []
        topics = {inside(root, t["path"]): t["id"] + ".md" for t in data["topics"]}
        def export(path, destination, pdf=False):
            text = path.read_text(encoding="utf-8")
            def link(match):
                target = match.group(2).strip("<>")
                suffix = match.group(3) or ""
                if pdf and not match.group(1).startswith("!") and not portable_target(target):
                    # The manuscript's label carries the human-readable source locator.
                    # Keep source links in Markdown, but never make the PDF depend on this PC.
                    return match.group(1)[1:-1]
                if target.startswith("source:"):
                    source_id, _, fragment = target[7:].partition("#")
                    target = Path(sources[source_id]["path"]).as_uri() + ("#"+fragment if fragment else "")
                elif not urlsplit(target).scheme and not target.startswith("#"):
                    name, _, fragment = target.partition("#")
                    local = (path.parent / unquote(name)).resolve()
                    if local in topics:
                        copied = topics_dir / topics[local]
                    else:
                        copied = assets / (sha(local)[:12] + local.suffix.lower())
                        shutil.copy2(local, copied)
                        if copied not in files:
                            files.append(copied)
                    import os
                    target = Path(os.path.relpath(copied, destination.parent)).as_posix()
                    if fragment:
                        target += "#" + fragment
                return match.group(1) + "(<" + target + ">" + suffix + ")"
            text = replace_links(text, link)
            text = MARKER.sub("", text)
            if data.get("limitations"):
                limitation = data["limitations"].strip() + "\n\n"
                if pdf:
                    frontmatter = re.match(r"\A---\s*\n.*?\n---[ \t]*\n", text, re.S)
                    position = frontmatter.end() if frontmatter else 0
                    text = text[:position] + "\n" + limitation + text[position:]
                else:
                    text += "\n\n" + limitation
            destination.write_text(text, encoding="utf-8")
            files.append(destination)
        for topic in data["topics"]:
            export(inside(root, topic["path"]), topics_dir / (topic["id"] + ".md"))
        index = folder / "index.md"
        index.write_text("# " + data["title"] + "\n\n" + "\n".join(
            f"- [{t['title']}](topics/{t['id']}.md) — {t['summary']}"
            + ("  \n  *" + " · ".join(t["keywords"]) + "*" if t.get("keywords") else "")
            for t in data["topics"]) +
            "\n\n" + data.get("limitations", "") + "\n", encoding="utf-8")
        files.append(index)
        export(inside(root, data["manuscript"]), folder / "reading.md", pdf=True)
        link_report = []
        for i, path in enumerate([folder / "reading.md", index] + [topics_dir / (t["id"]+".md") for t in data["topics"]]):
            targets, _ = parsed_links(path, pandoc, root / f"checks/links-output-{i}.log")
            expected = [m.group(2).strip("<>") for m in links(path.read_text(encoding="utf-8")) if not m.group(1).startswith("!")]
            if sorted(targets) != sorted(expected) or any(t.startswith("source:") for t in targets):
                raise ValueError(f"Exported links differ from rendered Markdown in {path.name}")
            link_report.append({"path": relative(root, path), "rendered_links": len(targets)})
        style = folder / "reading-style.typ"
        shutil.copy2(Path(__file__).resolve().parents[1] / "assets/reading.typ", style)
        files.append(style)
        for name in ("reading.yaml", "reading.lua"):
            shutil.copy2(Path(__file__).resolve().parents[1] / ("assets/"+name), folder / name)
            files.append(folder / name)
        execute([pandoc, "reading.md", "--standalone", "--toc", "-t", "typst", "-V", f"fontsize={size}pt",
                 "-V", f"mainfont={font}", "--metadata-file=reading.yaml", "--lua-filter=reading.lua",
                 "--include-before-body=reading-style.typ", "-o", "digest.typ"], root / "checks" / "pandoc.log", folder)
        # Typst's default root is the input directory, so assets stay under output/.
        execute([typst, "compile", "digest.typ", "digest.pdf"], root / "checks" / "typst.log", folder)
        pdf = folder / "digest.pdf"
        if not pdf.read_bytes().startswith(b"%PDF-"):
            raise ValueError("The renderer did not produce a PDF")
        pdf_links = inspect_pdf(pdf)
        write(folder / "links.json", {"passed": pdf_links["passed"], "parser": params["versions"]["pandoc"],
                                      "files": link_report, "pdf": pdf_links})
        files.append(folder / "links.json")
        if not pdf_links["passed"]:
            raise ValueError("PDF contains nonportable link actions; see output/links.json")
        files.extend([folder / "digest.typ", pdf])
        current_paths = {relative(root, p) for p in files}
        for name in set(previous) - current_paths:
            obsolete = inside(root, name)
            obsolete.relative_to(folder)
            if obsolete.is_file():
                obsolete.unlink()
        write(folder / "build.json", {"content_revision": report["content_revision"], "format": params,
                                      "files": {relative(root, p): sha(p) for p in files}})
        files.append(folder / "build.json")
        return files
    return operation(root, "publication", inputs, params, action)


def review(root, kind, note):
    root = Path(root)
    report = validate(root)
    if not report["passed"]:
        raise ValueError("Fix structural errors before recording a completed review")
    if not note.strip():
        raise ValueError("Describe the review actually performed and any limitations")
    item = {"kind": kind, "content_revision": report["content_revision"], "note": note,
            "performed_by": "agent", "status": "passed"}
    if kind == "visual":
        item["pdf_sha256"] = sha(root / "output" / "digest.pdf")
    write(root / "checks" / f"{kind}-review.json", item)
    return item


def release(root):
    root = Path(root)
    report = validate(root)
    errors = list(report["errors"])
    if read(root / "run.json")["operations"].get("publication", {}).get("state") != "completed":
        errors.append("The last publication operation did not complete")
    try:
        built = read(root / "output" / "build.json")
        if "output/links.json" not in built["files"] or read(root / "output/links.json").get("passed") is not True:
            errors.append("Missing rendered Markdown link verification; rebuild with the current helper")
        pdf_links = read(root / "output/links.json").get("pdf", {})
        if pdf_links.get("passed") is not True or pdf_links.get("sha256") != sha(root / "output/digest.pdf"):
            errors.append("Missing or stale portable PDF link verification; rebuild with the current helper")
        if built["content_revision"] != report.get("content_revision"):
            errors.append("Publication is stale")
        for path, digest in built["files"].items():
            if not inside(root, path).is_file() or sha(inside(root, path)) != digest:
                errors.append(f"Published artifact changed: {path}")
        for kind in ("content", "visual"):
            item = read(root / "checks" / f"{kind}-review.json")
            if item["content_revision"] != report.get("content_revision") or item["status"] != "passed":
                errors.append(f"Missing or stale {kind} review")
            if kind == "visual" and item["pdf_sha256"] != sha(root / "output" / "digest.pdf"):
                errors.append("Visual review refers to an older PDF")
    except (OSError, KeyError, ValueError) as exc:
        errors.append(str(exc))
    result = {"state": "ready" if not errors else "draft", "errors": errors,
              "limitations": report.get("warnings", []), "content_revision": report.get("content_revision")}
    write(root / "checks" / "release.json", result)
    return result

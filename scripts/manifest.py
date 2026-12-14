"""Create initial manifest metadata from authored topics, without rewriting prose."""
from pathlib import Path
import re
from citations import parse_citation
from common import read, relative, write
from markdown_links import block_links


def prepare(root, title, manuscript="publication/reading.md"):
    root = Path(root).resolve()
    target = root / "content/manifest.json"
    if target.exists():
        raise ValueError("Manifest already exists; edit it deliberately instead of overwriting metadata")
    run = read(root / "run.json")
    sources = {s["id"] for s in read(root / "sources.json")}
    topics, seen = [], set()
    for path in sorted((root / "content/topics").glob("*.md")):
        text = path.read_text(encoding="utf-8")
        heading = re.search(r"^# (.+)$", text, re.M)
        if not heading:
            raise ValueError(f"Missing topic title in {path.name}")
        blocks = []
        for ident, targets in block_links(text).items():
            if ident in seen:
                raise ValueError(f"Duplicate block ID: {ident}")
            seen.add(ident)
            refs = []
            for link in targets:
                if not link.startswith("source:"):
                    continue
                ref = parse_citation(link)
                if ref["source"] not in sources:
                    raise ValueError(f"Unknown source in {link}")
                if ref not in refs:
                    refs.append(ref)
            if not refs:
                raise ValueError(f"No rendered source citation for block {ident}")
            blocks.append({"id": ident, "sources": refs})
        if not blocks:
            raise ValueError(f"No content blocks in {path.name}")
        topics.append({"id": path.stem, "title": heading.group(1), "summary": heading.group(1),
                       "keywords": [], "path": relative(root, path), "blocks": blocks})
    if not topics:
        raise ValueError("Write marked content/topics/*.md first")
    value = {"schema_version": 1, "language": run["language"], "title": title,
             "manuscript": manuscript, "topics": topics, "evidence": [], "limitations": ""}
    write(target, value)
    return {"manifest": relative(root,target), "topics": len(topics), "blocks": len(seen),
            "next": "Set summaries and keywords, expand time points to supported intervals, add evidence and limitations, then author the manuscript and coverage before check."}

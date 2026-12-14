"""Local media operations; time values always refer to the original recording."""
from pathlib import Path
import re
import wave

from common import (current_agreement, execute, fingerprint, inside, interval, operation, probe,
                    read, relative, sha, source, version, write)


def limits(root, start=None, end=None):
    run = read(Path(root) / "run.json")
    lo, hi = run["scope"]
    start = lo if start is None else start
    end = hi if end is None else end
    interval(start, end, lo, hi)
    if start == end:
        raise ValueError("The interval must have positive duration")
    return run, start, end


def audio(root, start=None, end=None, ffmpeg="ffmpeg"):
    root = Path(root)
    run, start, end = limits(root, start, end)
    src = source(root, run["video"])
    tool_version = version(ffmpeg, "-version")
    sync = "aresample=16000:async=1:first_pts=0"
    tag = fingerprint([src["sha256"], start, end, ffmpeg, tool_version, sync])[:12]
    out = root / "evidence" / "audio" / f"{tag}.wav"
    params = {"start": start, "end": end, "rate": 16000, "channels": 1, "ffmpeg": ffmpeg,
              "version": tool_version, "filter": sync}
    def action():
        out.parent.mkdir(parents=True, exist_ok=True)
        execute([ffmpeg, "-hide_banner", "-nostdin", "-y", "-threads", 1, "-ss", start, "-i", src["path"],
                 "-t", end-start, "-vn", "-af", sync, "-ac", 1, "-ar", 16000, "-c:a", "pcm_s16le", "-threads", 1, out],
                out.with_suffix(".log"))
        with wave.open(str(out), "rb") as wav:
            duration = wav.getnframes() / wav.getframerate()
        if not duration:
            raise ValueError("No audio samples in this interval. Inspect track timing and silent regions.")
        write(out.with_suffix(".json"), {"source": src["id"], "source_sha256": src["sha256"], "offset": start,
                                       "end": start + duration, "requested_end": end, "filter": sync,
                                       "mapping": "original = audio_seconds + offset; leading gaps padded with silence"})
        return [out, out.with_suffix(".json"), out.with_suffix(".log")]
    result = operation(root, f"audio:{tag}", {src["id"]: src["sha256"]}, params, action)
    return out, result


def frame(root, at, ffmpeg="ffmpeg", width=1600):
    return frames(root, [at], ffmpeg, width)[0]


def frames(root, points, ffmpeg="ffmpeg", width=1600):
    """Verify the recording once for a batch. Keep every successful frame resumable."""
    root = Path(root)
    run = read(root / "run.json")
    for at in points:
        interval(at, at, *run["scope"])
        if at >= run["scope"][1]:
            raise ValueError("Frame times must precede the end of the selected interval")
    if width < 100:
        raise ValueError("Frame width must be at least 100 pixels")
    src = source(root, run["video"])
    tool_version = version(ffmpeg, "-version")
    return [_frame(root, src, at, ffmpeg, width, tool_version, run["scope"]) for at in dict.fromkeys(points)]


def _frame(root, src, at, ffmpeg, width, tool_version, scope):
    tag = fingerprint([src["sha256"], at, width, ffmpeg, tool_version])[:12]
    out = root / "evidence" / "frames" / f"{tag}.png"
    def action():
        out.parent.mkdir(parents=True, exist_ok=True)
        _, stderr = execute([ffmpeg, "-hide_banner", "-nostdin", "-y", "-ss", at, "-copyts",
                             "-i", src["path"], "-frames:v", 1, "-vf", "showinfo", out],
                            out.with_suffix(".log"))
        times = re.findall(r"\bn:\s*\d+.*?\bpts_time:([\d.eE+-]+)", stderr)
        if not times:
            raise ValueError("FFmpeg did not report source PTS; do not label the frame with a guessed time")
        pts = float(times[0])
        origin = float(src.get("media", {}).get("format", {}).get("start_time", 0))
        actual = round(pts - origin, 9)
        interval(actual, actual, *scope)
        if actual < at - 0.1 or actual >= scope[1]:
            raise ValueError("Unexpected timestamp origin in FFmpeg output; inspect the frame log")
        preview = out.with_name(out.stem + "-read.png")
        execute([ffmpeg, "-hide_banner", "-nostdin", "-y", "-i", out, "-vf",
                 f"scale={width}:-1", "-frames:v", 1, preview], out.with_name(out.stem + "-scale.log"))
        write(out.with_suffix(".json"), {"source": src["id"], "source_sha256": src["sha256"], "requested": at, "time": actual,
                                       "pts_time": pts, "container_start": origin,
                                       "original_sha256": sha(out),
                                       "original": relative(root, out), "readable": relative(root, preview)})
        return [out, preview, out.with_suffix(".json"), out.with_suffix(".log")]
    return operation(root, f"frame:{tag}", {src["id"]: src["sha256"]},
                     {"time": at, "width": width, "ffmpeg": ffmpeg, "version": tool_version}, action)


def crop(root, record, box, width=1600):
    """Make a reading copy from original pixels and retain its exact source rectangle."""
    from PIL import Image, __version__
    root = Path(root)
    run = read(root / "run.json")
    meta = inside(root, record)
    data = read(meta)
    src = source(root, run["video"])
    original = inside(root, data["original"])
    if data["source"] != src["id"] or data["source_sha256"] != src["sha256"]:
        raise ValueError("Frame belongs to a different recording revision")
    interval(data["time"], data["time"], *run["scope"])
    digest = sha(original)
    if digest != data.get("original_sha256"):
        raise ValueError("Original frame changed or unverified. Extract the frame again.")
    x, y, w, h = box
    if min(x, y) < 0 or min(w, h) <= 0 or not 100 <= width <= 8192:
        raise ValueError("Use a positive box and output width of 100 to 8192 pixels")
    params = {"box_xywh": list(box), "width": width, "pillow": __version__}
    inputs = {src["id"]: src["sha256"], relative(root, original): digest, relative(root, meta): sha(meta)}
    tag = fingerprint([inputs, params])[:16]
    target = root / "evidence/crops" / (tag + ".png")
    def action():
        target.parent.mkdir(parents=True, exist_ok=True)
        with Image.open(original) as image:
            if x+w > image.width or y+h > image.height:
                raise ValueError("Crop extends beyond the original frame")
            height = max(1, round(h * width / w))
            if height > 8192:
                raise ValueError("Reduce output width or select a wider box")
            region = image.crop((x, y, x+w, y+h))
            region.resize((width, height), Image.Resampling.LANCZOS).save(target)
        info = target.with_suffix(".json")
        write(info, dict(params, source=src["id"], source_sha256=src["sha256"], time=data["time"],
                         frame=relative(root, meta), original=data["original"], original_sha256=digest,
                         path=relative(root, target), sha256=sha(target)))
        return [target, info]
    return operation(root, "crop:" + tag, inputs, params, action)


def clip(root, start, end, ffmpeg="ffmpeg", ffprobe="ffprobe"):
    """Re-encode only a short approved interval, without other streams or file metadata."""
    root = Path(root)
    run, start, end = limits(root, start, end)
    src = source(root, run["video"])
    if not current_agreement(run, src) or run["agreement"]["media"] not in ("clips", "full"):
        raise ValueError("Preparing media for GPT needs a current clips or full agreement")
    if end > run["scope"][1] or (run["agreement"]["media"] == "clips"
                                   and start == 0 and end >= src["duration"]):
        raise ValueError("Select a subinterval within the approved scope")
    params = {"start": start, "end": end, "version": version(ffmpeg, "-version"),
              "ffprobe": version(ffprobe, "-version")}
    inputs = {src["id"]: src["sha256"], "agreement": fingerprint(run["agreement"])}
    tag = fingerprint([inputs, params])[:16]
    target = root / "evidence/clips" / (tag + ".mp4")
    def action():
        target.parent.mkdir(parents=True, exist_ok=True)
        log = target.with_suffix(".log")
        execute([ffmpeg, "-hide_banner", "-nostdin", "-y", "-threads", 1,
                 "-ss", start, "-i", src["path"], "-t", end-start, "-map", "0:v:0",
                 "-map", "0:a:0?", "-map_metadata", "-1", "-map_chapters", "-1",
                 "-c:v", "libx264", "-threads", 2, "-preset", "veryfast", "-crf", 18,
                 "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2", "-pix_fmt", "yuv420p",
                 "-c:a", "aac", "-movflags", "+faststart", target], log)
        info = probe(target, ffprobe)
        duration = float(info["format"]["duration"])
        if not any(s["codec_type"] == "video" for s in info["streams"]) or duration <= 0:
            raise ValueError("No usable video in selected interval")
        record = target.with_suffix(".json")
        write(record, dict(params, source=src["id"], source_sha256=src["sha256"],
                           path=relative(root, target), sha256=sha(target), offset=start,
                           duration=duration, has_audio=any(s["codec_type"] == "audio" for s in info["streams"]),
                           mapping="approximate original seconds = offset + clip seconds. Check original PTS."))
        return [target, record, log]
    return operation(root, "clip:" + tag, inputs, params, action)


def normalize(parts, source_id, start, end):
    """Keep overlap words by midpoint; retain raw segments separately for boundary review."""
    result = []
    for part in parts:
        offset = part["offset"]
        lo, hi = part["keep"]
        for segment in part["segments"]:
            kept = []
            for word in segment.get("words") or []:
                a, b = word["start"] + offset, word["end"] + offset
                interval(a, b, start, end)
                if lo <= (a + b) / 2 < hi:
                    kept.append(dict(word, start=a, end=b))
            if kept:
                result.append({"id": f"seg-{len(result)+1:06}", "source": source_id,
                               "start": kept[0]["start"], "end": kept[-1]["end"],
                               "text": "".join(w["word"] for w in kept).strip(), "words": kept,
                               "timing": "engine-estimated", "raw": part["raw"],
                               "raw_segment": segment["id"]})
            elif segment["text"].strip() and not segment.get("words"):
                a, b = offset + segment["start"], offset + segment["end"]
                interval(a, b, start, end)
                if lo <= (a+b)/2 < hi:
                    result.append({"id": f"seg-{len(result)+1:06}", "source": source_id,
                                   "start": a, "end": b, "text": segment["text"].strip(),
                                   "timing": "engine-estimated", "raw": part["raw"],
                                   "raw_segment": segment["id"]})
    return result



# Keep the original import surface for callers.
from speech import transcribe

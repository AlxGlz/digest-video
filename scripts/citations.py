"""Parse source references once for manifest preparation, checking and Pandoc verification."""
import math
import re
from urllib.parse import parse_qsl

NUMERIC = {"page", "slide", "paragraph", "line", "table"}
TEXT = {"sheet", "cell", "section", "heading", "shape", "range", "part", "file"}
CLOCK = re.compile(r"(?<![\d:])(?:(\d+):)?(\d+):([0-5]\d)(?![\d:])")


def parse_citation(target):
    source, sep, fragment = target.removeprefix("source:").partition("#")
    if not target.startswith("source:") or not source or not sep or not fragment:
        raise ValueError(f"Missing source or locator: {target}")
    items = parse_qsl(fragment, strict_parsing=True, keep_blank_values=True)
    values = dict(items)
    if len(values) != len(items) or not all(v.strip() for v in values.values()):
        raise ValueError(f"Repeated or empty locator: {target}")
    if set(values) == {"t"}:
        at = float(values["t"])
        if not math.isfinite(at) or at < 0:
            raise ValueError(f"Invalid source time: {target}")
        return {"source": source, "start": at, "end": at}
    if not values or set(values) - NUMERIC - TEXT:
        raise ValueError(f"Unsupported locator: {target}")
    for key in values.keys() & NUMERIC:
        values[key] = int(values[key])
        if values[key] < 1:
            raise ValueError(f"Expected a positive {key} number: {target}")
    return {"source": source, "locator": values}


def matches(ref, target):
    try:
        actual = parse_citation(target)
        if ref["source"] != actual["source"]:
            return False
        if "start" in ref:
            at = actual["start"]
            return (ref["start"] == at if ref["start"] == ref["end"]
                    else ref["start"] <= at < ref["end"])
        return bool(ref["locator"]) and all(actual["locator"].get(k) == v for k,v in ref["locator"].items())
    except (ValueError, KeyError, TypeError):
        return False


def check_target(target, label, sources, run):
    ref = parse_citation(target)
    item = sources.get(ref["source"])
    if item is None:
        raise ValueError(f"Unknown linked source: {target}")
    if ref["source"] == run["video"]:
        if "start" not in ref:
            raise ValueError(f"Use a timestamp for the recording: {target}")
        at = ref["start"]
        if not run["scope"][0] <= at < run["scope"][1] or at >= item["duration"]:
            raise ValueError(f"Time link outside the agreed recording range: {target}")
        clock = CLOCK.search(label)
        if clock:
            h, m, s = clock.groups()
            shown = int(h or 0) * 3600 + int(m)*60 + int(s)
            if abs(shown - at) >= 1:
                raise ValueError(f"Visible time differs from destination: {label} {target}")
        elif run.get("schema_version", 1) >= 2:
            raise ValueError(f"Label the source with a visible MM:SS or HH:MM:SS time: {target}")
    elif "start" in ref:
        raise ValueError(f"Use an attachment locator: {target}")
    else:
        locator = ref["locator"]
        for key in NUMERIC & locator.keys():
            maximum = item.get("counts", {}).get(key)
            if maximum is not None and locator[key] > maximum:
                raise ValueError(f"{key} exceeds available count {maximum}: {target}")
            if run.get("schema_version", 1) >= 2 and not re.search(rf"(?<!\d){locator[key]}(?!\d)", label):
                raise ValueError(f"Include the {key} number in the visible citation label: {target}")

"""The versioned JSON document (schema 1)."""

from __future__ import annotations

import hashlib
import json

from . import __version__


def utf16_offsets(text: str) -> list[int]:
    """m[i] = UTF-16 code units before code point i (len(text)+1 entries)."""
    out = [0]
    for ch in text:
        out.append(out[-1] + (2 if ord(ch) > 0xFFFF else 1))
    return out


def file_entry(r) -> dict:
    s = r.settings
    entry = {"path": r.path, "status": r.status, "reason": r.reason,
             "settings": {"target": s.target, "style": s.style, "only": list(s.only),
                          "skip": sorted(s.skip), "target_source": s.target_source}}
    if s.detected is not None:
        entry["settings"]["detected"] = {"uk": s.detected[0], "us": s.detected[1]}
    if not s.variety_conversion:
        entry["settings"]["variety_conversion"] = False
    if r.status == "error":
        return entry
    entry["input_sha256"] = hashlib.sha256(r.original.encode("utf-8")).hexdigest()
    m = utf16_offsets(r.original)
    entry["changes"] = [{"id": c.id, "pass": c.pass_, "check": c.check,
                         "start": m[c.start], "end": m[c.end],
                         "line": r.original.count("\n", 0, c.start) + 1,
                         "before": c.before, "after": c.after, "reason": c.reason,
                         "decided_by": c.decided_by, "confidence": round(c.confidence, 3),
                         "depends_on": list(c.depends_on)} for c in r.changes]
    m = utf16_offsets(r.output)
    entry["review"] = [_review_item(i, m) for i in r.review]
    entry["output"] = r.output
    return entry


def _review_item(i, m: list[int]) -> dict:
    """A review item with options is a question: it also gets its span in output
    (m maps output's code points to UTF-16), its options, its explanation when it has
    one, and its cache key."""
    out = {"pass": i.pass_, "line": i.line, "kind": i.kind, "check": i.check, "message": i.message}
    if not i.options:
        return out
    if i.start is not None:
        out["start"], out["end"] = m[i.start], m[i.end]
    out.update(options=list(i.options), suggestion=i.suggestion,
               confidence=None if i.confidence is None else round(i.confidence, 3),
               reason=i.reason)
    if i.explain:
        out["explain"] = i.explain
    out["key"] = i.key
    return out


def summary(endpoint, skipped) -> dict:
    ep = None if endpoint is None else {"url": endpoint.url, "model": endpoint.model,
                                        "source": endpoint.sources.get("url", "")}
    return {"schema": 1, "prosefix": __version__, "endpoint": ep,
            "skipped": [{"what": s.what, "why": s.why, "fix": s.fix} for s in skipped]}


def document(results, endpoint, skipped) -> dict:
    return {**summary(endpoint, skipped), "files": [file_entry(r) for r in results]}


def line(entry: dict, type_: str) -> str:
    """One compact JSON line, "type" first. ASCII-only, so no character can split the line."""
    return json.dumps({"type": type_, **entry}, separators=(",", ":"))

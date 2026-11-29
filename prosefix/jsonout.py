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


def settings(s) -> dict:
    """A file's settings: `style` as set, or null, and `guide`, the style guide in use;
    each with where it came from. `conventions` holds the named conventions that are set."""
    out = {"target": s.target, "style": s.style, "only": list(s.only), "skip": sorted(s.skip),
           "target_source": s.target_source, "guide": s.guide, "style_source": s.style_source,
           "voice": s.voice, "voice_source": s.voice_source}
    if s.conventions:
        out["conventions"] = dict(s.conventions)
    if s.detected is not None:
        out["detected"] = {"uk": s.detected[0], "us": s.detected[1]}
    if not s.variety_conversion:
        out["variety_conversion"] = False
    return out


def file_entry(r) -> dict:
    entry = {"path": r.path, "status": r.status, "reason": r.reason, "settings": settings(r.settings)}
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
    entry["review"] = [_review_item(i, r.output, m) for i in r.review]
    entry["output"] = r.output
    return entry


# adjudicate's reason for an item whose batch the model failed: "model error: <details>"
MODEL_ERROR = "model error"
_FAILED = MODEL_ERROR + ":"


def _review_item(i, output: str, m: list[int]) -> dict:
    """A review item gets its span in output when it has one (m maps output's code
    points to UTF-16). One with options is a question: it also gets its options, its
    explanation when it has one, and its cache key. Its message asks the question. Its
    reason gives no error's details: model_error reports those once."""
    out = {"pass": i.pass_, "line": i.line, "kind": i.kind, "check": i.check, "message": i.message}
    if i.start is not None:
        out["start"], out["end"] = m[i.start], m[i.end]
    if not i.options:
        return out
    out["message"] = question(None if i.start is None else output[i.start:i.end], i.options)
    out.update(options=list(i.options), suggestion=i.suggestion,
               confidence=None if i.confidence is None else round(i.confidence, 3),
               reason=MODEL_ERROR if i.reason.startswith(_FAILED) else i.reason)
    if i.explain:
        out["explain"] = i.explain
    out["key"] = i.key
    return out


def question(word: str | None, options) -> str:
    """"Keep 'monday', or change it to 'Monday' or 'today'?" An option equal to the word
    isn't repeated. Without a place in the output, the word is "it"."""
    keep = "it" if word is None else f"'{word}'"
    shown = [f"'{o}'" for o in options if o != word]
    if not shown:
        return f"Keep {keep}?"
    choices = shown[0] if len(shown) == 1 else f"{', '.join(shown[:-1])} or {shown[-1]}"
    return f"Keep {keep}, or change it to {choices}?"


def model_error(results) -> str | None:
    """The first model failure among the results' questions: its details, once."""
    for r in results:
        for i in r.review:
            if i.options and i.reason.startswith(_FAILED):
                return i.reason.removeprefix(_FAILED).strip()
    return None


def summary(endpoint, skipped, error: str | None = None) -> dict:
    """error: the run's first model failure (model_error), or None."""
    ep = None if endpoint is None else {"url": endpoint.url, "model": endpoint.model,
                                        "source": endpoint.sources.get("url", ""), "error": error}
    return {"schema": 1, "prosefix": __version__, "endpoint": ep,
            "skipped": [{"what": s.what, "why": s.why, "fix": s.fix} for s in skipped]}


def document(results, endpoint, skipped) -> dict:
    return {**summary(endpoint, skipped, model_error(results)), "files": [file_entry(r) for r in results]}


def line(entry: dict, type_: str) -> str:
    """One compact JSON line, "type" first. ASCII-only, so no character can split the line."""
    return json.dumps({"type": type_, **entry}, separators=(",", ":"))

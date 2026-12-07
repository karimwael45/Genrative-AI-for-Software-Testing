"""Usage and timing summaries over the model-call log (slice B, visibility).

Model response time is reported on its own. Browser time (inspection, later test runs) is a
different measurement and is never mixed into these averages. Reused (cached) results are
listed but excluded from every average, so the figures describe fresh model calls only.
"""
from __future__ import annotations

DEFAULT_KIND = "inspect_assist"  # log records written before slice B have no "kind"


def _average(entries: list[dict]) -> float | None:
    fresh = [e["responseTimeMs"] for e in entries if not e.get("cached") and e.get("responseTimeMs") is not None]
    return round(sum(fresh) / len(fresh), 1) if fresh else None


def _group(entries: list[dict]) -> dict:
    return {"calls": len(entries), "fresh": sum(1 for e in entries if not e.get("cached")),
            "averageResponseTimeMs": _average(entries)}


def summarize(entries: list[dict], session_started_at: str | None = None) -> dict:
    kinds: dict[str, list[dict]] = {}
    pages: dict[str, list[dict]] = {}
    for entry in entries:
        kinds.setdefault(entry.get("kind") or DEFAULT_KIND, []).append(entry)
        pages.setdefault(entry.get("sourceUrl") or "(unknown)", []).append(entry)
    fresh = [e for e in entries if not e.get("cached")]
    totals = _group(entries)
    result = {
        "calls": entries,
        "callCount": totals["calls"],
        "fresh": totals["fresh"],
        "averageResponseTimeMs": totals["averageResponseTimeMs"],
        "cachedCalls": len(entries) - len(fresh),
        "inputTokens": sum(e.get("inputTokens") or 0 for e in fresh),
        "outputTokens": sum(e.get("outputTokens") or 0 for e in fresh),
        "estimatedTokenCalls": sum(1 for e in fresh if e.get("tokenCountsEstimated")),
        "fallbackCalls": sum(1 for e in entries if e.get("fallbackUsed")),
        "byKind": {kind: _group(items) for kind, items in sorted(kinds.items())},
        "byPage": [{"sourceUrl": url, **_group(items)} for url, items in sorted(pages.items())],
    }
    if session_started_at:
        since = [e for e in entries if (e.get("loggedAt") or "") >= session_started_at]
        result["session"] = {"startedAt": session_started_at, **_group(since)}
    return result

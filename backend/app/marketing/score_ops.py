"""Lead Score / Math Operation helpers persisting adjustments on `Result`."""

from __future__ import annotations

import math
from typing import Any

from app.db.models.result import Result
from app.scraping.common.lead_score import lead_score

VALID_SCORE_OPS = ("add", "subtract", "set_delta", "reset_delta", "recalculate")
MAX_SCORE_REASONS = 25
MAX_REASON_LENGTH = 120


def apply_lead_score_op(
    result: Result,
    data: dict[str, Any],
    *,
    node_id: str,
    score_weights: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Apply a Lead Score / Math Operation to `result` and return outcome metadata."""
    op = str(data.get("operation") or "add").strip().lower()
    prev_info = lead_score(result, score_weights)
    prev_score = int(prev_info["value"])
    prev_delta = int(getattr(result, "score_delta", 0) or 0)

    if op not in VALID_SCORE_OPS:
        return {
            "outcome": "skipped",
            "applied": False,
            "operation": op,
            "previousScore": prev_score,
            "newScore": prev_score,
            "previousDelta": prev_delta,
            "newDelta": prev_delta,
            "summary": f"Skipped: invalid score operation '{op}'",
        }

    raw_pts = data.get("points", 10)
    try:
        pts_float = float(raw_pts) if raw_pts not in (None, "") else 0.0
        points = int(round(pts_float)) if math.isfinite(pts_float) else 0
    except (TypeError, ValueError, OverflowError):
        points = 0
    points = max(-100, min(100, points))

    reason = str(data.get("reason") or "").strip()[:MAX_REASON_LENGTH]
    dedupe_per_node = data.get("dedupePerNode") is not False

    reasons_list: list[dict[str, Any]] = [
        dict(item)
        for item in (getattr(result, "score_adjustment_reasons", None) or [])
        if isinstance(item, dict)
    ]

    if op == "recalculate":
        return {
            "outcome": "enriched",
            "applied": True,
            "operation": op,
            "previousScore": prev_score,
            "newScore": prev_score,
            "previousDelta": prev_delta,
            "newDelta": prev_delta,
            "summary": f"Recalculated lead score: {prev_score}/100 (delta {prev_delta:+d})",
        }

    if op == "reset_delta":
        result.score_delta = 0
        result.score_adjustment_reasons = []
        new_info = lead_score(result, score_weights)
        return {
            "outcome": "enriched",
            "applied": True,
            "operation": op,
            "previousScore": prev_score,
            "newScore": int(new_info["value"]),
            "previousDelta": prev_delta,
            "newDelta": 0,
            "summary": f"Reset score adjustments: {prev_score} → {new_info['value']}/100",
        }

    if op in {"add", "subtract"} and points == 0:
        return {
            "outcome": "skipped",
            "applied": False,
            "operation": op,
            "previousScore": prev_score,
            "newScore": prev_score,
            "previousDelta": prev_delta,
            "newDelta": prev_delta,
            "summary": f"Score adjustment is 0 pts — skipped ({prev_score}/100)",
        }

    if dedupe_per_node and op in {"add", "subtract"}:
        if any(item.get("nodeId") == node_id for item in reasons_list):
            return {
                "outcome": "skipped",
                "applied": False,
                "operation": op,
                "previousScore": prev_score,
                "newScore": prev_score,
                "previousDelta": prev_delta,
                "newDelta": prev_delta,
                "summary": f"Score rule already applied for this lead ({prev_score}/100)",
            }

    if op == "add":
        delta_change = abs(points)
        new_delta = max(-200, min(200, prev_delta + delta_change))
        label = reason or "Workflow bonus"
        reasons_list.append({"nodeId": node_id, "delta": delta_change, "reason": label})
    elif op == "subtract":
        delta_change = -abs(points)
        new_delta = max(-200, min(200, prev_delta + delta_change))
        label = reason or "Workflow penalty"
        reasons_list.append({"nodeId": node_id, "delta": delta_change, "reason": label})
    else:  # set_delta overwrites the entire cumulative delta, so replace stale reasons
        new_delta = max(-100, min(100, points))
        label = reason or "Workflow score adjustment"
        reasons_list = (
            [{"nodeId": node_id, "delta": new_delta, "reason": label}]
            if new_delta != 0
            else []
        )

    result.score_delta = new_delta
    result.score_adjustment_reasons = reasons_list[-MAX_SCORE_REASONS:]
    new_info = lead_score(result, score_weights)
    new_score = int(new_info["value"])

    return {
        "outcome": "enriched",
        "applied": True,
        "operation": op,
        "previousScore": prev_score,
        "newScore": new_score,
        "previousDelta": prev_delta,
        "newDelta": new_delta,
        "summary": (
            f"Lead score {prev_score} → {new_score}/100 "
            f"({label}: {new_delta:+d} total delta)"
        ),
    }

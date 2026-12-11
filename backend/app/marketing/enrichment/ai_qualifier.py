"""AI Lead Qualifier node using Anthropic Claude with strict JSON output."""

from __future__ import annotations

import json
import logging
from typing import Any

from anthropic import Anthropic

from app.db.models.result import Result

logger = logging.getLogger(__name__)


def qualify_lead_with_ai(
    result: Result,
    *,
    api_key: str | None,
    criteria_prompt: str,
    model: str = "claude-3-haiku-20240307",
) -> dict[str, Any]:
    """Evaluate a lead against custom qualification criteria via Anthropic."""
    if not api_key:
        return {
            "ok": False,
            "qualified": False,
            "reason": "Anthropic API key not configured",
            "tags": [],
        }

    lead_summary = {
        "name": result.name,
        "category": result.category,
        "city": result.city,
        "state": result.state,
        "website": result.website,
        "rating": result.rating,
        "reviews_count": result.reviews_count,
        "tech_stack": result.tech_stack,
        "sentiment_label": result.sentiment_label,
        "pain_points": result.pain_points,
        "is_unclaimed": result.is_unclaimed,
        "decision_maker": result.decision_maker,
    }
    prompt = (
        "You are a B2B lead qualification analyst. Evaluate this business lead against "
        "the user's qualification criteria.\n\n"
        f"Criteria:\n{criteria_prompt.strip()}\n\n"
        f"Lead:\n{json.dumps(lead_summary, indent=2)}\n\n"
        'Return ONLY valid JSON with no markdown fences:\n'
        '{"qualified": true, "reason": "short one-sentence reason", "tags": ["optional-tag"]}'
    )
    try:
        client = Anthropic(api_key=api_key)
        resp = client.messages.create(
            model=model,
            max_tokens=200,
            temperature=0.0,
            messages=[{"role": "user", "content": prompt}],
        )
        raw = resp.content[0].text.strip()
        if raw.startswith("```"):
            raw = raw.strip("`").removeprefix("json").strip()
        parsed = json.loads(raw)
        return {
            "ok": True,
            "qualified": bool(parsed.get("qualified")),
            "reason": str(parsed.get("reason") or "")[:300],
            "tags": [str(t).strip()[:40] for t in (parsed.get("tags") or []) if str(t).strip()][:5],
        }
    except Exception as exc:  # noqa: BLE001
        logger.warning("AI lead qualification failed", exc_info=True)
        return {"ok": False, "qualified": False, "reason": f"AI error: {exc}", "tags": []}

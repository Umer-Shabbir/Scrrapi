"""AI Lead Qualifier node using Anthropic Claude with strict JSON parsing."""

from __future__ import annotations

import json
import logging
import re
from functools import lru_cache
from typing import Any

from anthropic import Anthropic

from app.ai.icebreaker import ALLOWED_ICEBREAKER_MODELS, DEFAULT_ICEBREAKER_MODEL
from app.db.models.result import Result

logger = logging.getLogger(__name__)

_JSON_OBJ_RE = re.compile(r"\{.*\}", re.DOTALL)
_TAG_CLEAN_RE = re.compile(r"[^a-z0-9-]+")


def _coerce_bool(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        return val.strip().lower() in {"true", "yes", "1", "qualified", "fit"}
    if isinstance(val, (int, float)):
        return val != 0
    return False


def _clean_tags(raw_tags: Any) -> list[str]:
    if not isinstance(raw_tags, list):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in raw_tags:
        slug = _TAG_CLEAN_RE.sub("-", str(item or "").strip().lower()).strip("-")[:40]
        if slug and slug not in seen:
            seen.add(slug)
            out.append(slug)
        if len(out) >= 5:
            break
    return out


def parse_qualifier_response(raw_text: str) -> dict[str, Any]:
    """Extract and normalize JSON verdict from a Claude response."""
    text = (raw_text or "").strip()
    if not text:
        raise ValueError("Model returned empty response")
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE).strip()
    match = _JSON_OBJ_RE.search(text)
    if match:
        text = match.group(0)
    parsed = json.loads(text)
    if not isinstance(parsed, dict):
        raise ValueError("Model response JSON was not an object")
    if "qualified" not in parsed:
        raise ValueError("Model response missing 'qualified' field")
    return {
        "qualified": _coerce_bool(parsed.get("qualified")),
        "reason": str(parsed.get("reason") or "").strip()[:300],
        "tags": _clean_tags(parsed.get("tags")),
    }


@lru_cache(maxsize=8)
def _get_anthropic_client(api_key: str) -> Anthropic:
    return Anthropic(api_key=api_key, timeout=30.0)


def qualify_lead_with_ai(
    result: Result,
    *,
    api_key: str | None,
    criteria_prompt: str,
    model: str = DEFAULT_ICEBREAKER_MODEL,
) -> dict[str, Any]:
    """Evaluate a lead against custom qualification criteria via Anthropic."""
    if not api_key:
        return {
            "ok": False,
            "qualified": False,
            "reason": "Anthropic API key not configured",
            "tags": [],
        }

    if not (criteria_prompt or "").strip():
        return {
            "ok": False,
            "qualified": False,
            "reason": "No qualification criteria configured",
            "tags": [],
        }

    chosen_model = (
        model.strip()
        if model and model.strip() in ALLOWED_ICEBREAKER_MODELS
        else DEFAULT_ICEBREAKER_MODEL
    )

    lead_summary = {
        "name": result.name,
        "category": result.category,
        "city": result.city,
        "state": result.state,
        "country": result.country,
        "website": result.website,
        "has_email": bool((result.email or "").strip()),
        "has_phone": bool((result.phone or result.mobile_phone or "").strip()),
        "rating": result.rating,
        "reviews_count": result.reviews_count,
        "tech_stack": result.tech_stack,
        "sentiment_label": result.sentiment_label,
        "pain_points": result.pain_points,
        "tags": [t.strip() for t in (result.tags or "").split(",") if t.strip()][:12],
        "is_unclaimed": result.is_unclaimed,
        "decision_maker": result.decision_maker,
    }
    prompt = (
        "You are a B2B lead qualification analyst. Evaluate this business lead against "
        "the user's qualification criteria.\n\n"
        f"Criteria:\n{criteria_prompt.strip()[:1500]}\n\n"
        f"Lead:\n{json.dumps(lead_summary, indent=2)}\n\n"
        "Use only the lead facts provided above. Return ONLY valid JSON with no markdown fences:\n"
        '{"qualified": true, "reason": "short one-sentence reason", "tags": ["optional-tag"]}'
    )
    try:
        client = _get_anthropic_client(api_key)
        resp = client.messages.create(
            model=chosen_model,
            max_tokens=220,
            temperature=0.0,
            messages=[{"role": "user", "content": prompt}],
        )
        content = getattr(resp, "content", None) or []
        raw_text = ""
        for block in content:
            txt = getattr(block, "text", None)
            if isinstance(txt, str) and txt.strip():
                raw_text = txt
                break
        parsed = parse_qualifier_response(raw_text)
        return {"ok": True, **parsed}
    except Exception as exc:  # noqa: BLE001
        logger.warning("AI lead qualification failed", exc_info=True)
        return {
            "ok": False,
            "qualified": False,
            "reason": f"AI qualification failed ({type(exc).__name__})",
            "tags": [],
        }

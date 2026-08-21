"""Personalized cold-email icebreaker generation via Anthropic Claude."""

from __future__ import annotations

import logging
import re

from anthropic import AsyncAnthropic

logger = logging.getLogger(__name__)

DEFAULT_ICEBREAKER_MODEL = "claude-haiku-4-5-20251001"
ALLOWED_ICEBREAKER_MODELS = (
    "claude-haiku-4-5-20251001",
    "claude-sonnet-4-5-20250929",
)
ALLOWED_TONES = ("conversational", "warm", "direct", "consultative")

_LEADING_GREETING_RE = re.compile(
    r"^(?:subject\s*:[^\n]*\n+)?"
    r"(?:hi|hey|hello|dear|good\s+(?:morning|afternoon|evening))\b[^\n,!:]{0,40}[,!:][ \t]*",
    re.IGNORECASE,
)


def clean_icebreaker_text(raw: str | None) -> str | None:
    """Strip quotes, accidental greetings/subject lines, and extra whitespace."""
    if not raw:
        return None
    text = raw.strip()
    # Unwrap matching surrounding straight or curly quotes
    for lq, rq in (('"', '"'), ("'", "'"), ("\u201c", "\u201d"), ("\u2018", "\u2019")):
        if len(text) >= 2 and text.startswith(lq) and text.endswith(rq):
            text = text[1:-1].strip()
    text = _LEADING_GREETING_RE.sub("", text).strip()
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return None
    return text[:1000]


class IcebreakerGenerator:
    def __init__(self, api_key: str, *, model: str = DEFAULT_ICEBREAKER_MODEL):
        self.api_key = api_key
        self.model = (
            model.strip()
            if model and model.strip() in ALLOWED_ICEBREAKER_MODELS
            else DEFAULT_ICEBREAKER_MODEL
        )
        self.client = AsyncAnthropic(api_key=self.api_key)
        self.last_error: str | None = None

    async def generate_icebreaker(
        self,
        name: str | None,
        category: str | None,
        pain_points: list[str] | None,
        positive_highlights: list[str] | None,
        review_sentiment: str | None,
        *,
        city: str | None = None,
        state: str | None = None,
        rating: float | None = None,
        reviews_count: int | None = None,
        tech_stack: str | None = None,
        is_unclaimed: bool | None = None,
        tags: list[str] | None = None,
        tone: str = "conversational",
        custom_instructions: str | None = None,
    ) -> str | None:
        self.last_error = None
        if not self.api_key:
            self.last_error = "Anthropic API key not configured"
            return None

        # Refuse to burn tokens if we have zero useful context about the lead
        has_signal = any(
            [
                (name or "").strip(),
                pain_points,
                positive_highlights,
                rating is not None,
                reviews_count,
                (tech_stack or "").strip(),
                tags,
                (city or "").strip(),
            ]
        )
        if not has_signal:
            self.last_error = "Insufficient lead context to personalize an icebreaker"
            return None

        business_name = (name or "").strip() or "the business"
        biz_category = (category or "").strip() or "local business"
        location = ", ".join(p.strip() for p in (city or "", state or "") if p.strip())
        tone_clean = tone.strip().lower() if tone else "conversational"
        if tone_clean not in ALLOWED_TONES:
            tone_clean = "conversational"

        context_lines = [f"- Category: {biz_category}"]
        if location:
            context_lines.append(f"- Location: {location}")
        if rating is not None:
            rev_str = f" across {reviews_count} reviews" if reviews_count else ""
            context_lines.append(f"- Google Rating: {rating}{rev_str}")
        elif reviews_count:
            context_lines.append(f"- Review Count: {reviews_count}")
        if review_sentiment:
            context_lines.append(f"- General Review Sentiment: {review_sentiment}")
        if pain_points:
            context_lines.append(f"- Customer Pain Points / Audit Issues: {', '.join(pain_points)}")
        if positive_highlights:
            context_lines.append(f"- Customer Highlights: {', '.join(positive_highlights)}")
        if tech_stack and tech_stack.strip():
            context_lines.append(f"- Website Tech Stack: {tech_stack.strip()}")
        if is_unclaimed:
            context_lines.append("- Listing Status: Unclaimed Google Business Profile")
        if tags:
            context_lines.append(f"- Tags: {', '.join(tags[:8])}")

        extra_rule = ""
        if custom_instructions and custom_instructions.strip():
            guide = custom_instructions.strip()[:500]
            extra_rule = f"\nAdditional guidance from sender:\n{guide}\n"

        prompt = (
            "You are an expert sales development representative writing a personalized "
            '"icebreaker" for a cold email. Write a single, natural, highly specific '
            f"opening line (1-3 sentences max) for {business_name}.\n\n"
            "Business context available:\n"
            + "\n".join(context_lines)
            + extra_rule
            + "\nInstructions:\n"
            f"1. Tone: {tone_clean}.\n"
            "2. Reference only facts present above — never invent details or reviews.\n"
            "3. DO NOT pitch a product or sell directly. Just open the conversation.\n"
            "4. Keep it concise (under 50 words).\n"
            "5. Return ONLY the icebreaker text — no greetings (no 'Hi ...'), "
            "no subject line, no sign-offs, no quotes."
        )

        try:
            response = await self.client.messages.create(
                model=self.model,
                max_tokens=200,
                temperature=0.7,
                messages=[{"role": "user", "content": prompt}],
            )
            content = getattr(response, "content", None) or []
            raw_text = ""
            for block in content:
                txt = getattr(block, "text", None)
                if isinstance(txt, str) and txt.strip():
                    raw_text = txt
                    break
            cleaned = clean_icebreaker_text(raw_text)
            if not cleaned:
                self.last_error = "Model returned empty text"
                return None
            return cleaned
        except Exception as exc:  # noqa: BLE001
            self.last_error = str(exc)[:300]
            logger.warning(
                "AI icebreaker generation failed",
                exc_info=True,
                extra={"model": self.model},
            )
            return None

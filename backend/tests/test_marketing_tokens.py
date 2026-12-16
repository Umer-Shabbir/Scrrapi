"""Unit tests for Marketing personalization tokens and email extraction."""

from __future__ import annotations

import uuid

from app.db.models.marketing import EmailAccount
from app.db.models.result import Result
from app.marketing.tokens import build_lead_context, extract_primary_email, render_template


def test_extract_primary_email_picks_first_valid() -> None:
    assert extract_primary_email("not-an-email, Sales@Acme.COM, info@acme.com") == "sales@acme.com"
    assert extract_primary_email("   ") is None
    assert extract_primary_email(None) is None
    assert extract_primary_email("bad@@domain") is None


def test_render_template_tokens_and_fallbacks() -> None:
    ctx = {
        "decision_maker_first_name": "",
        "name": "Acme Plumbing",
        "city": "Austin",
    }
    out = render_template(
        "Hi {{decision_maker_first_name|there}}, quick note about {{name}} "
        "in {{city}} ({{missing|your area}})",
        ctx,
    )
    assert out == "Hi there, quick note about Acme Plumbing in Austin (your area)"


def test_render_template_escapes_html_when_requested() -> None:
    ctx = {"name": '<script>alert("x")</script>'}
    out = render_template("<p>{{name}}</p>", ctx, escape_html=True)
    assert "<script>" not in out
    assert "&lt;script&gt;" in out


def test_build_lead_context_derives_first_name_and_sender() -> None:
    result = Result(
        id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        name="Bright Dental",
        email="office@bright.example, billing@bright.example",
        decision_maker="Dr. Sarah Jenkins, Owner",
        phone="(512) 555-0100, (512) 555-0199",
        city="Dallas",
        rating=4.9,
        is_unclaimed=True,
    )
    account = EmailAccount(
        id=uuid.uuid4(),
        owner_id=uuid.uuid4(),
        label="Work Gmail",
        provider="gmail_oauth",
        email_address="alex@agency.example",
        sender_name="Alex Rivera",
        credentials_encrypted="x",
    )
    ctx = build_lead_context(result, account)
    assert ctx["decision_maker_first_name"] == "Sarah"
    assert ctx["email"] == "office@bright.example"
    assert ctx["phone"] == "(512) 555-0100"
    assert ctx["is_unclaimed"] == "Yes"
    assert ctx["sender_name"] == "Alex Rivera"
    assert ctx["sender_email"] == "alex@agency.example"

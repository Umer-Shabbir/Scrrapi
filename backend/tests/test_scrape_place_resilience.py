"""Regression tests for scrape_place persistence resilience and Beat queue routing."""

import uuid
from unittest.mock import MagicMock, patch

import pytest

from app.core.celery_app import TASK_QUEUES, celery_app
from app.db.models.job import Job
from app.db.models.result import Result, ResultHistory
from app.workers import tasks


def test_clamp_string_columns_truncates_overlong_result_fields():
    long_website = "https://api.whatsapp.com/send?phone=923413542699&text=" + ("x" * 700)
    result = Result(
        job_id=uuid.uuid4(),
        name="n" * 400,
        category="c" * 300,
        address="a" * 600,
        zip_code="54810-extra-digits-123456789",
        phone="1" * 600,
        email="e" * 1200,
        website=long_website,
        rating=4.8,
        latitude=31.45,
        longitude=74.29,
    )

    tasks._clamp_string_columns(result)

    assert len(result.website) == 500
    assert len(result.name) == 255
    assert len(result.category) == 255
    assert len(result.address) == 500
    assert len(result.zip_code) == 20
    assert len(result.phone) == 500
    assert len(result.email) == 1000
    assert result.rating == 4.8


def test_clamp_string_columns_preserves_short_and_none_values():
    result = Result(
        job_id=uuid.uuid4(),
        name="Acme Bakery",
        website="https://acme.example.com",
        email=None,
    )

    tasks._clamp_string_columns(result)

    assert result.name == "Acme Bakery"
    assert result.website == "https://acme.example.com"
    assert result.email is None


def test_record_history_clamps_long_email_to_500_chars():
    added: list[ResultHistory] = []

    class StubDb:
        def add(self, obj):
            added.append(obj)

    prior = Result(id=uuid.uuid4(), job_id=uuid.uuid4(), email="a" * 800)
    current = Result(id=uuid.uuid4(), job_id=uuid.uuid4(), email="b" * 900)

    tasks.record_history(StubDb(), current, prior)

    assert len(added) == 1
    assert added[0].field == "email"
    assert len(added[0].old_value) == 500
    assert len(added[0].new_value) == 500


def test_scrape_place_finishes_place_when_db_flush_raises():
    job_id = str(uuid.uuid4())
    target_id = str(uuid.uuid4())
    fake_job = Job(id=uuid.UUID(job_id), status="running", source="google")

    db = MagicMock()
    db.get.return_value = fake_job
    db.execute.return_value.all.return_value = []
    db.execute.return_value.scalar_one_or_none.return_value = None
    db.flush.side_effect = RuntimeError("db flush boom")

    finished: list[tuple[str, str | None]] = []
    events: list[str] = []

    async def fake_scrape_and_enrich(*_args, **_kwargs):
        return {
            "name": "Karachi Foods",
            "category": "Fast food restaurant",
            "address": "Main Road",
            "phone": "+92 341 3542699",
            "website": "https://api.whatsapp.com/send?phone=923413542699&text=" + ("a" * 600),
        }

    with (
        patch.object(tasks, "AppSessionLocal", return_value=db),
        patch.object(tasks, "_scrape_and_enrich", side_effect=fake_scrape_and_enrich),
        patch.object(tasks, "_target_area", return_value={"zip_code": "54810", "city": "Lahore"}),
        patch.object(tasks, "get_deep_crawl_enabled", return_value=False),
        patch.object(tasks, "get_deep_crawl_max_pages", return_value=5),
        patch.object(tasks, "get_email_verification_mode", return_value="off"),
        patch.object(tasks, "get_waterfall_enrichment_enabled", return_value=False),
        patch.object(tasks, "get_waterfall_providers", return_value=[]),
        patch.object(tasks, "get_all_waterfall_provider_keys", return_value={}),
        patch.object(tasks, "get_anthropic_api_key", return_value=None),
        patch.object(tasks, "get_tech_fingerprint_enabled", return_value=False),
        patch.object(
            tasks,
            "publish_job_event",
            side_effect=lambda _j, kind, **_kw: events.append(kind),
        ),
        patch.object(tasks, "_finish_place", side_effect=lambda _d, j, t: finished.append((j, t))),
    ):
        with pytest.raises(RuntimeError, match="db flush boom"):
            tasks.scrape_place.run(
                job_id,
                "https://www.google.com/maps/place/Karachi+Foods",
                "google",
                target_id,
            )

    db.rollback.assert_called()
    assert finished == [(job_id, target_id)]
    assert "place_error" in events


def test_every_beat_task_routes_to_a_consumed_queue():
    routes = celery_app.conf.task_routes or {}
    beat_schedule = celery_app.conf.beat_schedule or {}
    assert beat_schedule

    for name, entry in beat_schedule.items():
        task_name = entry["task"]
        assert task_name in routes, f"beat task {name} ({task_name}) is missing from task_routes"
        queue = routes[task_name]["queue"]
        assert queue in TASK_QUEUES, f"beat task {name} routes to unconsumed queue {queue!r}"

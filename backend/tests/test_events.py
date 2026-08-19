import asyncio
import json
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

from app.api.routers.jobs import _utc_iso
from app.core.events import (
    GLOBAL_STREAM_KEY,
    STREAM_START,
    entry_timestamp_iso,
    normalize_stream_id,
    publish_job_event,
    read_global_events,
    read_job_events,
    stream_key,
)


def test_normalize_stream_id():
    assert normalize_stream_id("1798597019855-0") == "1798597019855-0"
    assert normalize_stream_id("0-0") == "0-0"
    assert normalize_stream_id(None) == STREAM_START
    assert normalize_stream_id("") == STREAM_START
    assert normalize_stream_id("$") == STREAM_START
    assert normalize_stream_id("bad-id") == STREAM_START


def test_entry_timestamp_iso():
    assert entry_timestamp_iso("1798597019855-0") == "2026-12-30T02:16:59.855000Z"
    assert entry_timestamp_iso("invalid") is None


def test_publish_job_event_includes_utc_timestamp():
    fake_redis = MagicMock()
    with patch("app.core.events._sync_client", return_value=fake_redis):
        publish_job_event("job-123", "result", name="Karachi Foods")

    assert fake_redis.xadd.call_count == 2
    job_key, job_fields = fake_redis.xadd.call_args_list[0].args
    global_key, global_fields = fake_redis.xadd.call_args_list[1].args

    assert job_key == stream_key("job-123")
    assert global_key == GLOBAL_STREAM_KEY

    job_payload = json.loads(job_fields["payload"])
    global_payload = json.loads(global_fields["payload"])

    assert job_payload["type"] == "result"
    assert job_payload["name"] == "Karachi Foods"
    assert job_payload["timestamp"].endswith("Z")
    assert global_payload["jobId"] == "job-123"
    assert global_payload["timestamp"] == job_payload["timestamp"]


def test_read_events_derives_timestamp_for_legacy_entries():
    fake_async_redis = AsyncMock()
    fake_async_redis.xread.return_value = [
        (
            GLOBAL_STREAM_KEY,
            [
                (
                    "1798597019855-0",
                    {"payload": json.dumps({"jobId": "job-1", "type": "job_done"})},
                ),
                (
                    "1798597020000-0",
                    {
                        "payload": json.dumps(
                            {
                                "jobId": "job-1",
                                "type": "result",
                                "timestamp": "2026-12-30T02:17:00.123456Z",
                            }
                        )
                    },
                ),
            ],
        )
    ]

    with patch("app.core.events._async_client", return_value=fake_async_redis):
        events, cursor = asyncio.run(read_global_events("1798597019000-0"))

    fake_async_redis.xread.assert_awaited_once_with(
        {GLOBAL_STREAM_KEY: "1798597019000-0"}, count=500
    )
    assert cursor == "1798597020000-0"
    assert len(events) == 2
    assert events[0]["eventId"] == "1798597019855-0"
    assert events[0]["timestamp"] == "2026-12-30T02:16:59.855000Z"
    assert events[1]["eventId"] == "1798597020000-0"
    assert events[1]["timestamp"] == "2026-12-30T02:17:00.123456Z"


def test_read_job_events_passes_cursor_and_attaches_metadata():
    fake_async_redis = AsyncMock()
    fake_async_redis.xread.return_value = [
        (
            stream_key("job-1"),
            [("1798597019853-0", {"payload": json.dumps({"type": "target_done"})})],
        )
    ]

    with patch("app.core.events._async_client", return_value=fake_async_redis):
        events, cursor = asyncio.run(read_job_events("job-1", "1798597019000-0"))

    fake_async_redis.xread.assert_awaited_once_with(
        {stream_key("job-1"): "1798597019000-0"}, count=500
    )
    assert cursor == "1798597019853-0"
    assert events == [
        {
            "type": "target_done",
            "eventId": "1798597019853-0",
            "timestamp": "2026-12-30T02:16:59.853000Z",
        }
    ]


def test_utc_iso_formats_naive_and_aware_datetimes():
    naive = datetime(2026, 12, 30, 2, 16, 59)
    aware = datetime(2026, 12, 30, 7, 16, 59, tzinfo=UTC)
    assert _utc_iso(naive) == "2026-12-30T02:16:59Z"
    assert _utc_iso(aware) == "2026-12-30T07:16:59Z"

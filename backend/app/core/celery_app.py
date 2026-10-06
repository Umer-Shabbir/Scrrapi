"""Celery application instance, shared by API (task dispatch) and worker processes."""

import logging
import os
import subprocess
import sys
import tempfile
import time

from celery import Celery
from celery.signals import setup_logging as setup_logging_signal
from celery.signals import worker_process_init as worker_process_init_signal

from app.core.config import get_settings
from app.core.logging import configure_logging

settings = get_settings()

celery_app = Celery(
    "leadgen",
    broker=settings.redis_url,
    backend=settings.redis_url,
    include=["app.workers.tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    # A scrape task that dies with its worker (OOM-killed Chromium, container
    # restart) goes back on the queue instead of vanishing -- this is the piece
    # that replaces the legacy AutoRestartManager watchdog.
    task_reject_on_worker_lost=True,
    # Hard ceilings so one wedged browser can't hold a worker slot forever. The
    # soft limit raises SoftTimeLimitExceeded inside the task (retryable); the
    # hard limit kills the child process.
    task_soft_time_limit=settings.task_soft_time_limit_s,
    task_time_limit=settings.task_time_limit_s,
    # Backoff defaults for tasks that call `self.retry()` without a countdown.
    task_default_retry_delay=int(settings.task_retry_backoff_base_s),
    # Redis has no native "invisible while processing" semantics; this is how long
    # a task may run before the broker re-delivers it. Must stay above the hard
    # time limit or a slow scrape gets picked up twice.
    broker_transport_options={"visibility_timeout": settings.task_time_limit_s + 60},
    broker_connection_retry_on_startup=True,
    task_routes={
        "app.workers.tasks.scrape_google_maps": {"queue": "google_maps"},
        "app.workers.tasks.scrape_bing_maps": {"queue": "bing_maps"},
        "app.workers.tasks.scrape_place": {"queue": "places"},
        "app.workers.tasks.export_job": {"queue": "exports"},
        "app.workers.tasks.dispatch_due_schedules": {"queue": "exports"},
        "app.workers.tasks.purge_expired_exports": {"queue": "exports"},
        "app.workers.tasks.purge_expired_results": {"queue": "exports"},
        "app.workers.tasks.dispatch_due_automations": {"queue": "marketing"},
        "app.workers.tasks.run_automation_tick": {"queue": "marketing"},
        "app.workers.tasks.poll_marketing_replies": {"queue": "marketing"},
    },
    # Schedules screen: fires due schedules once a minute. Requires a beat
    # process alongside the worker(s): `celery -A app.core.celery_app beat`.
    beat_schedule={
        "dispatch-due-schedules": {
            "task": "app.workers.tasks.dispatch_due_schedules",
            "schedule": 60.0,
        },
        "dispatch-due-automations": {
            "task": "app.workers.tasks.dispatch_due_automations",
            "schedule": float(settings.marketing_poll_interval_s),
        },
        "poll-marketing-replies": {
            "task": "app.workers.tasks.poll_marketing_replies",
            "schedule": float(settings.marketing_reply_poll_interval_s),
        },
        # Export screen's retention sweep -- daily is plenty for a multi-day
        # expiry window; see Export.expires_at / settings.export_retention_days.
        "purge-expired-exports": {
            "task": "app.workers.tasks.purge_expired_exports",
            "schedule": 86400.0,
        },
        # Settings screen's Data Retention section -- see
        # app.workers.tasks.purge_expired_results for why this didn't exist
        # before (only whole-job deletion touched `results` previously).
        "purge-expired-results": {
            "task": "app.workers.tasks.purge_expired_results",
            "schedule": 86400.0,
        },
    },
)

# Queues a worker must consume to cover every task above (`celery -Q ...`).
TASK_QUEUES = ("google_maps", "bing_maps", "places", "exports", "marketing")


@setup_logging_signal.connect
def _configure_worker_logging(**_kwargs: object) -> None:
    """Take over Celery's logging setup so worker lines use the same structured
    format as the API (11.2). Connecting to this signal at all is what stops
    Celery from installing its own handlers over the top of ours."""
    configure_logging("worker", force=True)


@worker_process_init_signal.connect
def _dispose_db_pools_on_fork(**_kwargs: object) -> None:
    """Dispose inherited SQLAlchemy connection pools after prefork so child
    workers never share sockets with the parent or sibling workers."""
    try:
        from app.db.session import app_engine, geo_engine

        app_engine.dispose()
        geo_engine.dispose()
    except Exception:
        logging.getLogger("app.worker").warning(
            "failed to dispose DB engines on fork", exc_info=True
        )


def _acquire_once_per_boot_reap_guard(window_s: float = 30.0) -> bool:
    """Best-effort guard so a 64-worker prefork burst only runs the orphan reaper once."""
    marker = os.path.join(tempfile.gettempdir(), "leadgen_playwright_reap.lock")
    now = time.time()
    for _ in range(2):
        try:
            fd = os.open(marker, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            try:
                os.write(fd, str(os.getpid()).encode("ascii"))
            finally:
                os.close(fd)
            return True
        except FileExistsError:
            try:
                mtime = os.path.getmtime(marker)
            except OSError:
                continue
            if (now - mtime) < window_s:
                return False
            # Stale marker: unlink once and retry atomic O_CREAT|O_EXCL.
            try:
                os.unlink(marker)
            except FileNotFoundError:
                continue
            except OSError:
                return False
        except OSError:
            return True
    return False


@worker_process_init_signal.connect
def _reap_orphaned_playwright_drivers(**_kwargs: object) -> None:
    """Sweep leftover Playwright driver processes on worker startup.

    `task_time_limit` (see conf.update above) SIGKILLs a task's OS process when a
    browser wedges past the hard ceiling -- that's the intended backstop, but a
    SIGKILL skips every `finally: await browser.close()` in the scraper code, so
    the Chromium the dead task launched (and its Node "run-driver" host process)
    is orphaned instead of reaped.

    Only *truly orphaned* drivers (whose parent process is no longer alive) are
    terminated so multiple worker processes running in parallel never kill each
    other's active browsers. Set `REAP_ORPHANED_PLAYWRIGHT_ON_INIT=0` when a
    supervisor already swept orphans once before launching multiple workers.
    """
    if os.environ.get("REAP_ORPHANED_PLAYWRIGHT_ON_INIT", "1") == "0":
        return
    if not _acquire_once_per_boot_reap_guard():
        return

    logger = logging.getLogger("app.worker")
    try:
        if sys.platform == "win32":
            # Query Playwright driver processes and terminate only those whose
            # ParentProcessId no longer exists.
            ps_script = (
                "$live = @{}; "
                "Get-Process | ForEach-Object { $live[$_.Id] = $true }; "
                "Get-CimInstance Win32_Process | "
                "Where-Object { $_.CommandLine -like '*playwright*driver*run-driver*' "
                "-and -not $live.ContainsKey([int]$_.ParentProcessId) } | "
                "Select-Object -ExpandProperty ProcessId"
            )
            result = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps_script],
                capture_output=True,
                text=True,
                timeout=15,
            )
            pids = [line.strip() for line in result.stdout.splitlines() if line.strip().isdigit()]
            for pid in pids:
                subprocess.run(
                    ["taskkill", "/PID", pid, "/T", "/F"],
                    capture_output=True,
                    timeout=10,
                )
            if pids:
                logger.info("reaped orphaned playwright drivers", extra={"count": len(pids)})
        else:
            # On POSIX, orphaned child processes are reparented to PID 1.
            result = subprocess.run(
                ["pgrep", "-P", "1", "-f", "playwright.*driver.*run-driver"],
                capture_output=True,
                text=True,
                timeout=15,
            )
            pids = [line.strip() for line in result.stdout.splitlines() if line.strip().isdigit()]
            for pid in pids:
                subprocess.run(["kill", "-9", pid], capture_output=True, timeout=10)
            if pids:
                logger.info("reaped orphaned playwright drivers", extra={"count": len(pids)})
    except Exception:
        # Best effort -- a failed sweep must never block the worker from starting.
        logger.warning("orphaned playwright driver sweep failed", exc_info=True)

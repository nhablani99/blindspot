"""Runs check_overdue_tasks every 5 minutes inside the API process (APScheduler, per the approved stack).

BackgroundScheduler runs the job in a thread, which suits the synchronous database driver. Several
API workers each run their own scheduler; that is safe because every task and post is claimed with
FOR UPDATE SKIP LOCKED (app/agents/memory.py), so two runs never act on the same row.
"""

import logging
from collections.abc import Callable
from datetime import UTC, datetime

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger
from sqlmodel import Session

from app.agents.memory import check_overdue_tasks
from app.agents.routes import get_mailer, get_polisher
from app.db import engine

logger = logging.getLogger(__name__)

JOB_ID = "check_overdue_tasks"
INTERVAL_MINUTES = 5


# One scheduled pass over every account; errors are logged, never raised into the scheduler thread.
def run_scheduled_check() -> None:
    try:
        with Session(engine) as session:
            check_overdue_tasks(session, mailer=get_mailer(), polisher=get_polisher(), now=datetime.now(UTC))
    except Exception:
        logger.exception("memory_scheduled_run_failed")


# A scheduler (not yet started) that runs `job` every 5 minutes, one run at a time; a run missed
# while the previous one was still going is skipped rather than queued.
def build_scheduler(job: Callable[[], None] = run_scheduled_check) -> BackgroundScheduler:
    scheduler = BackgroundScheduler(timezone=UTC)
    scheduler.add_job(
        job,
        IntervalTrigger(minutes=INTERVAL_MINUTES, timezone=UTC),
        id=JOB_ID,
        max_instances=1,
        coalesce=True,
        replace_existing=True,
    )
    return scheduler

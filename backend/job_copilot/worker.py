import logging
import os
import threading
import time
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Any, NamedTuple
from uuid import UUID

from job_copilot import (
    check_in_email,
    eval_runs,
    gateway,
    jobs,
    pack_writing,
    postings,
    profile,
    rating,
    retention,
    search,
)
from job_copilot.db import connect, current_user_id
from job_copilot.jobs import JobKind

log = logging.getLogger(__name__)

IDLE_SECONDS = 2.0


Handler = Callable[[UUID, dict[str, Any]], None]


class Handlers(NamedTuple):
    """A kind of job: its work, what to record if it fails, so one failure never blocks the
    queue, and what follows once it's done, whether it worked or not."""

    work: Handler
    failed: Handler
    after: Handler | None = None


# The day clean-up last ran, so it runs once a day while the app is running.
# ponytail: kept in memory, so a restart cleans up again that day; harmless, as it's idempotent.
_cleaned_on: date | None = None


def daily_clean_up(now: datetime) -> None:
    """Delete what's past its retention period, and send queued trace deletions, once a day."""
    global _cleaned_on
    if _cleaned_on == now.date():
        return
    _cleaned_on = now.date()
    try:
        retention.clean_up()
        retention.send_trace_deletions()
    except Exception as error:  # Clean-up never stops the worker; it tries again tomorrow.
        log.warning("Retention clean-up failed: %s", type(error).__name__)
    try:
        check_in_email.send_due(current_user_id(), now)
    except Exception as error:  # A failed email never stops the worker; it tries again tomorrow.
        log.warning("Check-in email failed: %s", type(error).__name__)


def finish_interrupted_evals() -> None:
    """Finish runs a crash left open, so what they recorded shows and counts."""
    eval_runs.finish_interrupted_runs(current_user_id())


def queue_eval_run_after_a_change() -> None:
    """Check a new version of the prompts or Verification once, as the app starts with it."""
    eval_runs.start(current_user_id(), eval_runs.Reason.AFTER_A_CHANGE)


HANDLERS: dict[JobKind, Handlers] = {
    "process_posting": Handlers(
        postings.process_posting, postings.posting_failed, postings.after_filter
    ),
    "extract_evidence": Handlers(profile.extract_evidence, profile.mark_extraction_failed),
    "rate_match": Handlers(rating.rate_match, postings.rating_failed),
    "rescore_match": Handlers(rating.rescore_match, rating.rescore_failed),
    "search": Handlers(search.run_search, search.finish_search, postings.after_search),
    "generate_pack": Handlers(pack_writing.generate_pack, pack_writing.pack_failed),
    jobs.EVAL_CASE: Handlers(eval_runs.run_case, eval_runs.case_failed, eval_runs.case_done),
}


def _run(job: dict[str, Any]) -> None:
    handlers = HANDLERS.get(job["kind"])
    try:
        if handlers is None:
            log.error("Dropped job with unknown kind: %s", job["kind"])
            return
        try:
            handlers.work(job["user_id"], job["payload"])
        except Exception as error:
            log.warning("Job %s failed: %s", job["kind"], type(error).__name__)
            try:
                handlers.failed(job["user_id"], job["payload"])
            except Exception as error:
                # Logged, so the job is still done and what follows it still runs below.
                log.warning(
                    "Recording a failed %s job failed: %s", job["kind"], type(error).__name__
                )
    finally:
        # Done before what follows, which may wait for work still queued or running.
        with connect() as conn:
            jobs.done(conn, job)
    if handlers is not None and handlers.after is not None:
        handlers.after(job["user_id"], job["payload"])


def run_once() -> bool:
    """Process one queued job. Returns False when the queue is empty."""
    # The job is claimed and committed before any model call, so a failure can never pay twice.
    with connect() as conn:
        job = jobs.claim(conn)
    if job is None:
        return False
    _run(job)
    return True


def _work(until_empty: bool) -> None:
    """One worker thread: run jobs, waiting when there are none."""
    while True:
        try:
            if run_once():
                continue
            if until_empty:
                with connect() as conn:
                    # Another thread's job may still queue more, so stop only when none is left.
                    if not jobs.any_left(conn):
                        return
        except Exception:
            # A database error never stops the thread; it tries again after a wait.
            log.exception("Worker thread failed to take a job")
        # A test waits only briefly, for another thread's job that may queue more.
        time.sleep(0.05 if until_empty else IDLE_SECONDS)


def run_workers(threads: int, until_empty: bool = False) -> None:
    """Run jobs on this many threads at once; with until_empty, return when the queue is empty.

    A claimed job stays queued, as taken, until it's done, and Filter and ratings take their own
    locks, so threads never run a job twice or start ratings while Filter still runs."""
    workers = [
        threading.Thread(target=_work, args=(until_empty,), name=f"worker-{n}")
        for n in range(threads)
    ]
    for thread in workers:
        thread.start()
    for thread in workers:
        thread.join()


def _clean_up_daily() -> None:
    while True:
        try:
            daily_clean_up(datetime.now(UTC))
        except Exception:
            log.exception("Daily clean-up failed")
        time.sleep(IDLE_SECONDS)


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    gateway.load_provider_library()
    # Before any thread runs, so no job still running is taken for a stopped worker's.
    with connect() as conn:
        jobs.forget_taken(conn)
    finish_interrupted_evals()
    queue_eval_run_after_a_change()
    # Nothing else that spends on models starts here: Eval Runs start with a search, on
    # request, or once above when the prompts or Verification changed.
    threading.Thread(target=_clean_up_daily, name="clean-up", daemon=True).start()
    # ponytail: 3 by default, as free and low-rate models hit rate limits sooner with more;
    # rate-limit per provider before raising it much.
    run_workers(int(os.environ.get("WORKER_THREADS", "3")))


if __name__ == "__main__":
    main()

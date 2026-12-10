import logging
import os
import threading
import time
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID

from job_copilot import (
    check_in_email,
    eval_runs,
    filter,
    jobs,
    pack_writing,
    profile,
    rating,
    retention,
    search,
)
from job_copilot.db import connect, current_user_id
from job_copilot.jobs import JobKind

log = logging.getLogger(__name__)

IDLE_SECONDS = 2.0
MAX_TITLE_LENGTH = 120


def _clean_title(answer: str) -> str | None:
    """Model output is untrusted: keep one short line with no control characters."""
    for line in answer.splitlines():
        title = profile.strip_controls(line)
        if title:
            return title[:MAX_TITLE_LENGTH]
    return None


def _process_posting(user_id: UUID, posting_id: str) -> None:
    with connect() as conn:
        posting = conn.execute(
            "SELECT text, search_id FROM job_postings WHERE id = %s AND user_id = %s",
            (posting_id, user_id),
        ).fetchone()
    if posting is None:
        return
    if not filter.is_english(posting["text"]):
        _save(user_id, posting_id, status="filtered", reason="Not written in English")
        return
    facts = filter.read_facts(user_id, posting["text"])
    title = _clean_title(facts.title)
    if title is None:
        raise ValueError("The model returned no title")
    decision = filter.decide(facts, filter.preferences_for(user_id))
    with connect() as conn:
        decision = filter.limit_nearby(conn, user_id, posting_id, decision)
        _write(
            conn,
            user_id,
            posting_id,
            status="received" if decision.passed else "filtered",
            reason=decision.reason,
            title=title,
            posting_type=facts.posting_type,
            salary_note=decision.salary_note,
            nearby=decision.nearby_place is not None,
        )
        # A pasted posting is rated at once; a search's wait for the rest of its run.
        if decision.passed and posting["search_id"] is None:
            rating.queue_rating(conn, user_id, posting_id)


def _save(
    user_id: UUID,
    posting_id: str,
    *,
    status: str,
    reason: str | None,
    title: str | None = None,
    posting_type: str | None = None,
    salary_note: str | None = None,
    nearby: bool = False,
) -> None:
    with connect() as conn:
        _write(
            conn,
            user_id,
            posting_id,
            status=status,
            reason=reason,
            title=title,
            posting_type=posting_type,
            salary_note=salary_note,
            nearby=nearby,
        )


def _write(
    conn: Any,
    user_id: UUID,
    posting_id: str,
    *,
    status: str,
    reason: str | None,
    title: str | None = None,
    posting_type: str | None = None,
    salary_note: str | None = None,
    nearby: bool = False,
) -> None:
    conn.execute(
        # A Source gives its own title; only pasted postings need the model's.
        """UPDATE job_postings SET status = %s, filter_reason = %s,
                   title = CASE WHEN external_id IS NULL THEN COALESCE(%s, title) ELSE title END,
                   posting_type = %s, salary_note = %s, nearby = %s
               WHERE id = %s AND user_id = %s""",
        (status, reason, title, posting_type, salary_note, nearby, posting_id, user_id),
    )


def _mark_unavailable(user_id: UUID, posting_id: str) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE job_postings SET status = 'model_unavailable' WHERE id = %s AND user_id = %s",
            (posting_id, user_id),
        )


def _process_posting_job(user_id: UUID, payload: dict[str, Any]) -> None:
    _process_posting(user_id, payload["job_posting_id"])


def _posting_failed(user_id: UUID, payload: dict[str, Any]) -> None:
    _mark_unavailable(user_id, payload["job_posting_id"])


Handler = Callable[[UUID, dict[str, Any]], None]


def _run_eval_case(user_id: UUID, payload: dict[str, Any]) -> None:
    # Imported here, so only the worker loads DeepEval, and only when evals run.
    from job_copilot import evals

    evals.run_queued_case(user_id, payload["run_id"], payload["case_id"])


def _eval_case_failed(user_id: UUID, payload: dict[str, Any]) -> None:
    eval_runs.case_not_recorded(user_id, payload["run_id"], payload["case_id"])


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
    eval_runs.queue_run_after_a_change(current_user_id())


# Each kind of job, and what to record if it fails, so one failure never blocks the queue.
HANDLERS: dict[JobKind, tuple[Handler, Handler]] = {
    "process_posting": (_process_posting_job, _posting_failed),
    "extract_evidence": (profile.extract_evidence, profile.mark_extraction_failed),
    "rate_match": (rating.rate_match, rating.mark_not_rated),
    "rescore_match": (rating.rescore_match, rating.rescore_failed),
    "search": (search.run_search, search.finish_search),
    "generate_pack": (pack_writing.generate_pack, pack_writing.pack_failed),
    jobs.EVAL_CASE: (_run_eval_case, _eval_case_failed),
}


def _found_by_search(user_id: UUID, posting_id: str) -> bool:
    with connect() as conn:
        row = conn.execute(
            "SELECT search_id FROM job_postings WHERE id = %s AND user_id = %s",
            (posting_id, user_id),
        ).fetchone()
    return row is not None and row["search_id"] is not None


def _run(job: dict[str, Any]) -> None:
    handlers = HANDLERS.get(job["kind"])
    try:
        if handlers is None:
            log.error("Dropped job with unknown kind: %s", job["kind"])
            return
        work, on_failure = handlers
        try:
            work(job["user_id"], job["payload"])
        except Exception as error:
            log.warning("Job %s failed: %s", job["kind"], type(error).__name__)
            try:
                on_failure(job["user_id"], job["payload"])
            except Exception as error:
                # Logged, so the job is still done and an Eval Run still finishes below.
                log.warning(
                    "Recording a failed %s job failed: %s", job["kind"], type(error).__name__
                )
    finally:
        # Done before the checks below, which wait for work still queued or running.
        with connect() as conn:
            jobs.done(conn, job)
    if job["kind"] == jobs.EVAL_CASE:
        eval_runs.finish_runs(job["user_id"], job["payload"]["run_id"])
    # A search, or Filter on one of its postings, may be the last step before its ratings start.
    if job["kind"] == "search" or (
        job["kind"] == "process_posting"
        and _found_by_search(job["user_id"], job["payload"]["job_posting_id"])
    ):
        rating.queue_ratings(job["user_id"])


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

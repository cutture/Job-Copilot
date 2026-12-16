"""The Eval Runs page, whether evals are failing, starting and finishing each run, deleting
runs past their retention period, and the runs Challengers compare.

It never runs a case, so it doesn't import DeepEval. A run fails when a case whose
labels the owner has checked fails; unchecked cases show but aren't trusted yet. A run where
nothing checked passed or failed, as when the Eval Runs cap is used up, changes nothing.
"""

import json
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from importlib.metadata import version
from pathlib import Path
from typing import Any
from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from job_copilot import caps, gateway, jobs, model_rules, model_steps
from job_copilot.db import EVAL_USER_ID, UserId, connect
from job_copilot.tracked_scores import CaseScores, TrackedScore, scores_for

router = APIRouter()

CASES_FILE = Path(__file__).parent.parent / "evals" / "cases.json"
# A case of run `r` is still queued.
CASES_QUEUED = jobs.queued_for(jobs.EVAL_CASE, "r.id", "r.user_id")
WORKER_STOPPED = "The worker stopped during this case"
NOT_RECORDED = "The worker couldn't record this case"
FIX_WORKER = "The worker: its log names the error"


def load_cases(cases_file: Path = CASES_FILE) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads(cases_file.read_text(encoding="utf-8"))
    return loaded


# Challengers tried weekly; Sonnet elsewhere runs by hand, at about $0.70 a run.
CHALLENGERS = (
    # Free and from another model family; its terms allow training, so Filter only.
    gateway.Challenger("filter", model_rules.GEMINI_POSTING),
    gateway.Challenger("rating", model_rules.GROQ_PERSONAL),
    gateway.Challenger("pack", model_rules.GROQ_PERSONAL),
    # Paid: about $0.15 a run, with writing on Haiku, or $0.60 a month.
    gateway.Challenger("verification", model_rules.SONNET),
)
CHALLENGER_EVERY_DAYS = 7
# The model steps a Challenger can take over: those with scores to judge it on.
CHALLENGER_STEPS = tuple(name for name, step in model_steps.STEPS.items() if step.scores)
PACK_LABELS = model_steps.PACK_CASE_LABELS
Challenger = gateway.Challenger


def uses_step(case: dict[str, Any], step: str) -> bool:
    """Whether a case reaches this model step, by the labels its record names."""
    record, labels = model_steps.STEPS[step], case["expect"].keys()
    if record.cases_with:
        return bool(record.cases_with & labels)
    return bool(record.cases_without) and not record.cases_without & labels


def for_challenger(case: dict[str, Any], challenger: Challenger | None) -> dict[str, Any]:
    """The case as a Challenger runs it: one that stops after its step, as rating does, is
    judged on that step's labels only."""
    judged_on = challenger and model_steps.STEPS[challenger.step].judged_on
    if not judged_on:
        return case
    return {**case, "expect": {k: v for k, v in case["expect"].items() if k in judged_on}}


def start_run(conn: Any, owner: UUID, challenger: Challenger | None = None) -> Any:
    """A new Eval Run's row, with its id and started_at."""
    step, model = challenger or (None, None)
    return conn.execute(
        """INSERT INTO eval_runs
             (user_id, deepeval_version, challenger_step, challenger_model, fingerprint)
           VALUES (%s, %s, %s, %s, %s) RETURNING id, started_at""",
        (owner, version("deepeval"), step, model, _fingerprint()),
    ).fetchone()


def _fingerprint() -> str:
    # Imported here: the fingerprint reads the steps' modules, which import this one.
    from job_copilot import fingerprint

    return fingerprint.current()


def challenger_of(owner: UUID, run_id: int) -> Challenger | None:
    with connect() as conn:
        row: Any = conn.execute(
            """SELECT challenger_step, challenger_model FROM eval_runs
               WHERE id = %s AND user_id = %s""",
            (run_id, owner),
        ).fetchone()
    if row is None or row["challenger_step"] is None:
        return None
    return Challenger(row["challenger_step"], row["challenger_model"])


def _queue_cases(conn: Any, owner: UUID, run_id: int, case_ids: list[str]) -> None:
    jobs.queue(
        conn,
        owner,
        jobs.EVAL_CASE,
        *({"run_id": run_id, "case_id": case_id} for case_id in case_ids),
    )


def record_result(
    owner: UUID,
    run_id: int,
    case: dict[str, Any],
    status: str,
    hard_failure: bool,
    reason: str,
    fix_area: str | None,
    scores: CaseScores | None = None,
    models: dict[str, str] | None = None,
) -> None:
    """Store one case's result, unless the run already has one for it."""
    with connect() as conn:
        conn.execute(
            """INSERT INTO eval_results (user_id, run_id, case_id, area, status,
                                        hard_failure, labels_checked, reason, fix_area,
                                        scores, scores_checked, models)
               SELECT %(owner)s, %(run_id)s, %(case_id)s, %(area)s, %(status)s,
                      %(hard)s, %(checked)s, %(reason)s, %(fix_area)s,
                      %(scores)s, %(scores_checked)s, %(models)s
               WHERE NOT EXISTS (SELECT 1 FROM eval_results e
                                 WHERE e.user_id = %(owner)s AND e.run_id = %(run_id)s
                                   AND e.case_id = %(case_id)s)""",
            {
                "owner": owner,
                "run_id": run_id,
                "case_id": case["id"],
                "area": case["area"],
                "status": status,
                "hard": hard_failure,
                "checked": case["labels_checked"],
                "reason": reason,
                "fix_area": fix_area,
                "scores": scores and scores.model_dump_json(),
                # Only labels added for Tracked Scores wait for the owner's check.
                "scores_checked": case.get("scores_checked", True),
                "models": json.dumps(models) if models else None,
            },
        )


# On free models only, a search day's run happens at most this often, to spare their limits.
FREE_RUN_EVERY_DAYS = 7


class Reason(StrEnum):
    """Why a run on the person's models starts. A Challenger is a reason too: its weekly
    trial."""

    SEARCH_DAY = "search_day"
    # The prompts or Verification changed since the person's last run.
    AFTER_A_CHANGE = "after_a_change"
    # The owner pressed Run evals now.
    ASKED = "asked"
    # A step's approved model changed.
    MODEL_CHANGED = "model_changed"


# Taken by anything that starts a run on the person's models, so two can't start together.
RUN_LOCK = "SELECT pg_advisory_xact_lock(hashtext('eval run on the person''s models'))"
# A run on the person's models that hasn't finished.
RUNNING = """SELECT 1 FROM eval_runs WHERE user_id = %s AND challenger_model IS NULL
             AND finished_at IS NULL"""


def start(
    owner: UUID,
    reason: Reason | Challenger,
    now: datetime | None = None,
    cases_file: Path = CASES_FILE,
) -> bool:
    """Start an Eval Run for a reason, unless that reason's rules say none is due; each case
    is its own queued job. Whether a run on the person's models started.

    A search day also starts each Challenger's weekly run, so nothing runs on a day the app
    isn't used.
    """
    now = now or datetime.now(UTC)
    if isinstance(reason, gateway.Challenger):
        _start_challenger(owner, reason, now, cases_file)
        return False
    # Read before the connection opens, as reading it takes a connection of its own.
    free = reason == Reason.SEARCH_DAY and not gateway.model_status(owner).paid
    with connect() as conn:
        conn.execute(RUN_LOCK)
        started = _due(conn, owner, reason, now, free)
        if started:
            case_ids = [case["id"] for case in load_cases(cases_file)["cases"]]
            _queue_cases(conn, owner, start_run(conn, owner)["id"], case_ids)
    if reason == Reason.SEARCH_DAY:
        for challenger in CHALLENGERS:
            _start_challenger(owner, challenger, now, cases_file)
    return started


def _due(conn: Any, owner: UUID, reason: Reason, now: datetime, free: bool) -> bool:
    """Whether a run on the person's models is due, for each reason.

    A changed model is checked at once, even while a run is under way. Otherwise none is due
    while one is under way, so runs never pile up in the queue.
    """
    if reason == Reason.MODEL_CHANGED:
        return True
    if conn.execute(RUNNING, (owner,)).fetchone():
        return False
    match reason:
        case Reason.ASKED:
            return True
        case Reason.SEARCH_DAY:
            # Due unless one started today, or this week on free models only.
            days = FREE_RUN_EVERY_DAYS if free else 1
            recent = conn.execute(
                # The day starts at midnight UTC, whatever the database's time zone.
                """SELECT 1 FROM eval_runs WHERE user_id = %(owner)s
                   AND challenger_model IS NULL
                   AND started_at >= date_trunc('day', %(now)s::timestamptz AT TIME ZONE 'UTC')
                                     AT TIME ZONE 'UTC' - (%(days)s - 1) * interval '1 day'""",
                {"owner": owner, "now": now, "days": days},
            ).fetchone()
            return recent is None
        case Reason.AFTER_A_CHANGE:
            # Only for someone who has run evals before, and only once per change: any run
            # on it counts, even one that failed, so restarts don't spend again. The banner
            # asks more, a passing run, so it stays until a search-day or requested run passes.
            own_runs: Any = conn.execute(
                """SELECT bool_or(fingerprint IS NOT DISTINCT FROM %s) AS checked,
                          count(*) AS runs
                   FROM eval_runs WHERE user_id = %s AND challenger_model IS NULL""",
                (_fingerprint(), owner),
            ).fetchone()
            return bool(own_runs["runs"] and not own_runs["checked"])


def _start_challenger(owner: UUID, challenger: Challenger, now: datetime, cases_file: Path) -> None:
    """A Challenger's weekly run, on the cases that use its step.

    A Challenger already approved for its step, or one that may not take the step's data yet,
    such as Groq before Zero Data Retention is confirmed, isn't run.
    """
    step, model = challenger
    if not gateway.challenger_can_run(owner, challenger):
        return
    with connect() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('challenger run'))")
        recent = conn.execute(
            """SELECT 1 FROM eval_runs WHERE user_id = %s
               AND challenger_step = %s AND challenger_model = %s
               AND started_at > %s::timestamptz - %s * interval '1 day'""",
            (owner, step, model, now, CHALLENGER_EVERY_DAYS),
        ).fetchone()
        if recent:
            return
        cases = load_cases(cases_file)["cases"]
        run = start_run(conn, owner, challenger)
        _queue_cases(conn, owner, run["id"], [c["id"] for c in cases if uses_step(c, step)])


def case_not_recorded(owner: UUID, run_id: int, case_id: str) -> None:
    """A case job that failed outside its case still shows in its run, as failed."""
    for case in load_cases()["cases"]:
        if case["id"] == case_id:
            record_result(owner, run_id, case, "failed", False, NOT_RECORDED, FIX_WORKER)


def finish_interrupted_runs(owner: UUID, cases_file: Path = CASES_FILE) -> None:
    """When the worker starts: finish runs a crash left open, each missing case as not run.

    ponytail: a run started by hand, from the command line, is open with no queued cases too,
    so a worker restart while it runs finishes it early; mark runs started by hand if that bites.
    """
    with connect() as conn:
        open_runs = conn.execute(
            f"""SELECT r.id FROM eval_runs r
               WHERE r.user_id = %s AND r.finished_at IS NULL
                 AND NOT {CASES_QUEUED}""",
            (owner,),
        ).fetchall()
    cases = load_cases(cases_file)["cases"]
    for run in open_runs:
        for case in cases:
            record_result(owner, run["id"], case, "did_not_run", False, WORKER_STOPPED, None)
        finish_runs(owner, run["id"])


def finish_runs(owner: UUID, run_id: int) -> None:
    """Finish the run once no case of it is left queued."""
    with connect() as conn:
        conn.execute(
            # ponytail: a run's cost is all eval spending since it started, so two runs at
            # once would count each other's; tag model calls with their run if they overlap.
            f"""UPDATE eval_runs r SET finished_at = now(),
                   cost_usd = (SELECT COALESCE(sum(c.cost_usd), 0) FROM model_calls c
                               WHERE c.user_id = %(eval_user)s AND c.created_at >= r.started_at)
               WHERE r.user_id = %(owner)s AND r.id = %(run_id)s AND r.finished_at IS NULL
                 AND NOT {CASES_QUEUED}""",
            {"eval_user": EVAL_USER_ID, "owner": owner, "run_id": run_id},
        )


# Each finished run's verdict: failing, passing, or neither when nothing checked was judged.
RUN_VERDICTS = """
    SELECT r.id, r.finished_at, r.fingerprint,
           bool_or(e.labels_checked AND e.status = 'failed') AS failing,
           bool_or(e.labels_checked AND e.status = 'passed') AS judged
    FROM eval_runs r
    LEFT JOIN eval_results e ON e.run_id = r.id AND e.user_id = r.user_id
    WHERE r.user_id = %(user_id)s AND r.finished_at IS NOT NULL
      -- A Challenger's results never turn on the banner or Extra care.
      AND r.challenger_model IS NULL
    GROUP BY r.id, r.finished_at, r.fingerprint
"""


class EvalRunSummary(BaseModel):
    id: int
    started_at: datetime
    finished_at: datetime | None
    cost_usd: Decimal | None
    passed: int
    failed: int
    did_not_run: int
    hard_failures: int
    # Results of cases whose labels the owner hasn't checked yet.
    unchecked: int
    # The step and model a Challenger run tried; None for the person's own models.
    challenger_step: str | None = None
    challenger_label: str | None = None
    challenger_name: str | None = None


class EvalCaseResult(BaseModel):
    case_id: str
    area: str
    status: str
    hard_failure: bool
    labels_checked: bool
    reason: str
    # Where to look first to fix a failure.
    fix_area: str | None
    # The model each step used, both named for the person.
    models: dict[str, str] | None = None


class EvalRun(EvalRunSummary):
    deepeval_version: str
    results: list[EvalCaseResult]
    # How well each step did across the run's checked cases, beside its Hard Failures.
    tracked_scores: list[TrackedScore]


class EvalStatus(BaseModel):
    failing: bool
    # When the current failing streak began; Packs made since then need extra care.
    failing_since: datetime | None
    # The prompts or Verification changed and no run has passed on them yet.
    unchecked_change: bool = False


SUMMARY = """
    SELECT r.id, r.started_at, r.finished_at, r.cost_usd, r.deepeval_version,
           r.challenger_step, r.challenger_model,
           count(*) FILTER (WHERE e.status = 'passed') AS passed,
           count(*) FILTER (WHERE e.status = 'failed') AS failed,
           count(*) FILTER (WHERE e.status = 'did_not_run') AS did_not_run,
           count(*) FILTER (WHERE e.hard_failure) AS hard_failures,
           count(*) FILTER (WHERE NOT e.labels_checked) AS unchecked
    FROM eval_runs r
    LEFT JOIN eval_results e ON e.run_id = r.id AND e.user_id = r.user_id
    WHERE r.user_id = %(user_id)s AND (%(run_id)s::bigint IS NULL OR r.id = %(run_id)s)
    GROUP BY r.id
    ORDER BY r.id DESC
"""


@router.get("/api/eval-runs")
def list_eval_runs(user_id: UserId) -> list[EvalRunSummary]:
    with connect() as conn:
        rows = conn.execute(SUMMARY + " LIMIT 60", {"user_id": user_id, "run_id": None}).fetchall()
    return [EvalRunSummary(**_with_challenger_named(row)) for row in rows]


def _with_challenger_named(row: Any) -> dict[str, Any]:
    """A run's row with its Challenger's step and model named for the person."""
    step, model = row["challenger_step"], row["challenger_model"]
    return {
        **row,
        "challenger_label": step and model_steps.step_label(step),
        "challenger_name": model and model_rules.model_name(model),
    }


@router.get("/api/eval-runs/{run_id}")
def get_eval_run(run_id: int, user_id: UserId) -> EvalRun:
    with connect() as conn:
        row: Any = conn.execute(SUMMARY, {"user_id": user_id, "run_id": run_id}).fetchone()
        if row is None:
            raise HTTPException(404, "This Eval Run no longer exists. Go back to Eval Runs.")
        results = conn.execute(
            """SELECT case_id, area, status, hard_failure, labels_checked, reason, fix_area,
                      scores, scores_checked, models
               FROM eval_results WHERE run_id = %s AND user_id = %s ORDER BY id""",
            (run_id, user_id),
        ).fetchall()
    return EvalRun(
        **_with_challenger_named(row),
        results=[
            EvalCaseResult(
                **{
                    **r,
                    "models": r["models"]
                    and {
                        model_steps.step_label(step): model_rules.model_name(m)
                        for step, m in r["models"].items()
                    },
                }
            )
            for r in results
        ],
        tracked_scores=_scores_of(results),
    )


def _scores_of(results: list[Any]) -> list[TrackedScore]:
    counted = [
        {**r, "scores": CaseScores.model_validate(r["scores"])} for r in results if r["scores"]
    ]
    return scores_for(counted)


def run_tracked_scores(conn: Any, owner: UUID, run_id: int) -> list[TrackedScore]:
    """One run's Tracked Scores."""
    results = conn.execute(
        """SELECT labels_checked, scores, scores_checked FROM eval_results
           WHERE run_id = %s AND user_id = %s""",
        (run_id, owner),
    ).fetchall()
    return _scores_of(results)


class EvalPlan(BaseModel):
    # A run on the person's models is under way, so Run evals now waits for it.
    running: bool
    # About what a run costs, from the last few; None before any finished.
    estimate_usd: Decimal | None
    # The Eval Runs cap, which the invented eval person holds, and what's spent towards
    # it this month.
    cap_usd: Decimal
    spent_usd: Decimal
    # When the next run happens without Run evals now.
    next_run: str


@router.get("/api/eval-plan")
def get_eval_plan(user_id: UserId) -> EvalPlan:
    """What the next Eval Run costs and when it happens, for the Run evals now button."""
    paid = gateway.model_status(user_id).paid
    with connect() as conn:
        running = conn.execute(RUNNING, (user_id,)).fetchone() is not None
        estimate: Any = conn.execute(
            """SELECT avg(cost_usd) AS usd FROM (
                   SELECT cost_usd FROM eval_runs
                   WHERE user_id = %s AND challenger_model IS NULL
                     AND finished_at IS NOT NULL AND cost_usd IS NOT NULL
                   ORDER BY started_at DESC LIMIT 3) recent""",
            (user_id,),
        ).fetchone()
        cap, spent = caps.cap_and_spent(conn, EVAL_USER_ID)
    next_run = (
        "With your first Search now on a day without one yet."
        if paid
        else "With your first Search now a week after the last run, as free models are in use."
    )
    return EvalPlan(
        running=running,
        estimate_usd=estimate["usd"],
        cap_usd=cap,
        spent_usd=spent,
        next_run=next_run,
    )


@router.post("/api/eval-runs/now", status_code=202)
def run_evals_now(user_id: UserId) -> EvalPlan:
    """Start an Eval Run on the person's models now, unless one is already under way."""
    if not start(user_id, Reason.ASKED):
        raise HTTPException(
            409, "An Eval Run is already running. Its results show here when it finishes."
        )
    return get_eval_plan(user_id)


def eval_status(conn: Any, user_id: UUID) -> EvalStatus:
    """Whether the latest judged run failed, and since when evals have been failing."""
    runs = conn.execute(
        f"SELECT * FROM ({RUN_VERDICTS}) v WHERE failing OR judged ORDER BY finished_at",
        {"user_id": user_id},
    ).fetchall()
    since = None
    current = _fingerprint()
    passed_now = any(r["fingerprint"] == current and not r["failing"] for r in runs)
    has_run = conn.execute(
        "SELECT 1 FROM eval_runs WHERE user_id = %s AND challenger_model IS NULL LIMIT 1",
        (user_id,),
    ).fetchone()
    for run in runs:
        if run["failing"]:
            since = since or run["finished_at"]
        else:
            since = None
    return EvalStatus(
        failing=since is not None,
        failing_since=since,
        unchecked_change=has_run is not None and not passed_now,
    )


@router.get("/api/evals/status")
def get_eval_status(user_id: UserId) -> EvalStatus:
    with connect() as conn:
        return eval_status(conn, user_id)


# --- The Eval Case job -------------------------------------------------------------------


def run_case(user_id: UUID, payload: dict[str, Any]) -> None:
    # Imported here, so only the worker loads DeepEval, and only when evals run.
    from job_copilot import evals

    evals.run_queued_case(user_id, payload["run_id"], payload["case_id"])


def case_failed(user_id: UUID, payload: dict[str, Any]) -> None:
    case_not_recorded(user_id, payload["run_id"], payload["case_id"])


def case_done(user_id: UUID, payload: dict[str, Any]) -> None:
    finish_runs(user_id, payload["run_id"])


# An Eval Run is kept this long, then deleted with its results.
RUN_MONTHS = 12
_DELETES_ON = f"(r.started_at + interval '{RUN_MONTHS} months')::date"


def delete_due(conn: Any, owner: UUID) -> None:
    """Delete the runs past their retention period, and their results."""
    conn.execute(
        f"""DELETE FROM eval_results e USING eval_runs r
            WHERE e.run_id = r.id AND e.user_id = r.user_id AND r.user_id = %s
              AND {_DELETES_ON} <= current_date""",
        (owner,),
    )
    conn.execute(
        f"DELETE FROM eval_runs r WHERE user_id = %s AND {_DELETES_ON} <= current_date",
        (owner,),
    )


# What Challengers compare. Read here, so they needn't know the tables.


def challengers_tried(conn: Any, owner: UUID) -> list[Challenger]:
    """Each Challenger that has had a run, on a step that may have one."""
    rows = conn.execute(
        """SELECT DISTINCT challenger_step AS step, challenger_model AS model FROM eval_runs
           WHERE user_id = %s AND challenger_step = ANY(%s)""",
        (owner, list(CHALLENGER_STEPS)),
    ).fetchall()
    return [Challenger(r["step"], r["model"]) for r in rows]


def challenger_runs(conn: Any, owner: UUID, challenger: Challenger) -> list[Any]:
    """A Challenger's finished runs, newest first, each with its summary."""
    rows: list[Any] = conn.execute(
        f"""SELECT * FROM ({SUMMARY}) s
            WHERE challenger_step = %(step)s AND challenger_model = %(model)s
              AND finished_at IS NOT NULL
            ORDER BY started_at DESC""",
        {"user_id": owner, "run_id": None, "step": challenger.step, "model": challenger.model},
    ).fetchall()
    return rows


def comparable_runs(conn: Any, owner: UUID, since: datetime) -> list[int]:
    """Finished runs on the person's models started since then, newest first."""
    rows = conn.execute(
        """SELECT id FROM eval_runs WHERE user_id = %s AND challenger_model IS NULL
           AND finished_at IS NOT NULL AND started_at >= %s ORDER BY id DESC""",
        (owner, since),
    ).fetchall()
    return [r["id"] for r in rows]


def models_of(conn: Any, owner: UUID, run_id: int) -> dict[str, str] | None:
    """The model each step used across a run, or None if some step used more than one."""
    rows = conn.execute(
        "SELECT models FROM eval_results WHERE run_id = %s AND user_id = %s AND models IS NOT NULL",
        (run_id, owner),
    ).fetchall()
    seen: dict[str, set[str]] = {}
    for row in rows:
        for step, model in row["models"].items():
            seen.setdefault(step, set()).add(model)
    if any(len(models) > 1 for models in seen.values()):
        return None
    return {step: models.pop() for step, models in seen.items()}

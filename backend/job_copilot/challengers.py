"""Model recommendations: a Challenger that qualifies for a model step, and the owner approving
it or switching back.

A Challenger qualifies after three Challenger runs about a week apart with no Hard Failures,
which do no worse than the current model on any of the step's judged scores, in the same weeks
and on the same models for every other step, and better on one; a Verification Challenger must
be better at catching Traps. It must be able to take the step's data now, and last month's
total, with that step repriced at its rates, must fit the monthly cap. Nothing switches until
the owner approves.
"""

from datetime import timedelta
from decimal import Decimal
from statistics import mean
from typing import Any
from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from job_copilot import caps, eval_runs, gateway, model_rules, model_steps
from job_copilot.db import UserId, connect

router = APIRouter()

RUNS_NEEDED = 3
# Challenger runs count only when this far apart, so three come from three weeks.
RUNS_APART = timedelta(days=6)
# How far back spending is priced for the cost check.
USE_DAYS = 30


class ScoreComparison(BaseModel):
    score: str
    # Averages over the runs compared, as percentages.
    challenger: float
    current: float


class ModelRecommendation(BaseModel):
    step: str
    label: str
    model: str
    model_name: str
    current_name: str
    runs: list[int]
    compared: list[ScoreComparison]
    # Last month's total spending, with this step repriced at the Challenger's rates.
    projected_monthly_usd: Decimal


class Choice(BaseModel):
    step: str
    model: str


class StepModel(BaseModel):
    step: str
    label: str
    model_name: str
    # Whether the owner approved this model, rather than it being the step's default.
    approved: bool


def _same_other_steps(a: dict[str, str], b: dict[str, str], step: str) -> bool:
    return all(a[s] == b[s] for s in a.keys() & b.keys() if s != step)


def _weekly(runs: list[Any]) -> list[Any]:
    """The newest runs, keeping only those about a week before the one kept after them."""
    kept: list[Any] = []
    for run in runs:
        if not kept or kept[-1]["started_at"] - run["started_at"] >= RUNS_APART:
            kept.append(run)
    return kept[:RUNS_NEEDED]


def _averages(conn: Any, owner: UUID, run_ids: list[int], names: set[str]) -> dict[str, float]:
    values: dict[str, list[int]] = {name: [] for name in names}
    for run_id in run_ids:
        for score in eval_runs.run_tracked_scores(conn, owner, run_id):
            if score.name in names and score.value is not None:
                values[score.name].append(score.value)
    return {name: mean(found) for name, found in values.items() if found}


def _projected_monthly(conn: Any, owner: UUID, challenger: gateway.Challenger) -> Decimal:
    """Last month's total spending, with the step's own calls repriced at the Challenger's rates."""
    calls = list(model_steps.STEPS[challenger.step].calls)
    spent: Any = conn.execute(
        f"""SELECT COALESCE(sum(cost_usd), 0) AS total,
                   COALESCE(sum(cost_usd) FILTER (WHERE user_id = %(owner)s
                                                    AND step = ANY(%(calls)s)), 0) AS step_cost,
                   COALESCE(sum(input_tokens) FILTER (WHERE user_id = %(owner)s
                                                        AND step = ANY(%(calls)s)), 0) AS input,
                   COALESCE(sum(output_tokens) FILTER (WHERE user_id = %(owner)s
                                                         AND step = ANY(%(calls)s)), 0) AS output
            FROM model_calls WHERE user_id = ANY(%(spenders)s)
              AND created_at > now() - interval '{USE_DAYS} days'""",
        {"owner": owner, "calls": calls, "spenders": list(caps.spenders(owner))},
    ).fetchone()
    repriced = model_rules.price(challenger.model, spent["input"], spent["output"])
    projected: Decimal = spent["total"] - spent["step_cost"] + repriced
    return projected


def _recommendation(
    conn: Any, owner: UUID, challenger: gateway.Challenger
) -> ModelRecommendation | None:
    step, model = challenger
    if not gateway.challenger_can_run(owner, challenger):
        return None
    challenger_runs = _weekly(eval_runs.challenger_runs(conn, owner, challenger))
    if len(challenger_runs) < RUNS_NEEDED or any(r["hard_failures"] for r in challenger_runs):
        return None
    dismissed = conn.execute(
        """SELECT 1 FROM dismissed_recommendations
           WHERE user_id = %s AND step = %s AND model = %s AND dismissed_at >= %s""",
        (owner, step, model, max(r["finished_at"] for r in challenger_runs)),
    ).fetchone()
    if dismissed:
        return None
    challenger_models = [eval_runs.models_of(conn, owner, r["id"]) for r in challenger_runs]
    if any(m is None for m in challenger_models):
        return None
    since = min(r["started_at"] for r in challenger_runs)
    regular = eval_runs.comparable_runs(conn, owner, since)
    regular_models = [(run_id, eval_runs.models_of(conn, owner, run_id)) for run_id in regular]
    current = next((m[step] for _, m in regular_models if m and step in m), None)
    if current is None or current == model:
        return None
    # Compared only on the same models: the step's current one, and every other step's.
    current_runs = [
        run_id
        for run_id, used in regular_models
        if used
        and used.get(step) == current
        and all(_same_other_steps(used, c or {}, step) for c in challenger_models)
    ]
    judged = model_steps.STEPS[step].scores
    theirs = _averages(conn, owner, [r["id"] for r in challenger_runs], set(judged))
    ours = _averages(conn, owner, current_runs, set(judged))
    compared = [name for name in judged if name in theirs and name in ours]

    def ahead(name: str, of: dict[str, float], than: dict[str, float]) -> bool:
        return of[name] > than[name] if judged[name] else of[name] < than[name]

    if not compared or any(ahead(n, ours, theirs) for n in compared):
        return None
    must = model_steps.STEPS[step].must_win_on
    better_on = [must] if must else compared
    if not any(n in compared and ahead(n, theirs, ours) for n in better_on):
        return None
    projected = _projected_monthly(conn, owner, challenger)
    cap, _ = caps.cap_and_spent(conn, owner)
    if projected > cap:
        return None
    return ModelRecommendation(
        step=step,
        label=model_steps.STEPS[step].label,
        model=model,
        model_name=model_rules.model_name(model),
        current_name=model_rules.model_name(current),
        runs=[r["id"] for r in challenger_runs],
        compared=[
            ScoreComparison(score=n, challenger=theirs[n], current=ours[n]) for n in compared
        ],
        projected_monthly_usd=projected,
    )


def recommendations(owner: UUID) -> list[ModelRecommendation]:
    with connect() as conn:
        found = [
            _recommendation(conn, owner, challenger)
            for challenger in eval_runs.challengers_tried(conn, owner)
        ]
    return [r for r in found if r]


@router.get("/api/model-recommendations")
def get_recommendations(user_id: UserId) -> list[ModelRecommendation]:
    return recommendations(user_id)


NOT_RECOMMENDED = "That model isn't recommended for this step now. Reload the page to see what is."


@router.post("/api/model-recommendations/approve")
def approve(choice: Choice, user_id: UserId) -> list[StepModel]:
    """Use the recommended model for its step, and check it with an Eval Run straight away."""
    if not any((r.step, r.model) == (choice.step, choice.model) for r in recommendations(user_id)):
        raise HTTPException(409, NOT_RECOMMENDED)
    with connect() as conn:
        conn.execute(
            """INSERT INTO step_models (user_id, step, model) VALUES (%s, %s, %s)
               ON CONFLICT (user_id, step) DO UPDATE SET model = excluded.model,
                                                         approved_at = now()""",
            (user_id, choice.step, choice.model),
        )
    eval_runs.start(user_id, eval_runs.Reason.MODEL_CHANGED)
    return get_step_models(user_id)


@router.post("/api/model-recommendations/dismiss")
def dismiss(choice: Choice, user_id: UserId) -> list[ModelRecommendation]:
    with connect() as conn:
        conn.execute(
            """INSERT INTO dismissed_recommendations (user_id, step, model) VALUES (%s, %s, %s)
               ON CONFLICT (user_id, step, model) DO UPDATE SET dismissed_at = now()""",
            (user_id, choice.step, choice.model),
        )
    return recommendations(user_id)


@router.get("/api/step-models")
def get_step_models(user_id: UserId) -> list[StepModel]:
    """Each step a Challenger can take over, and the model it starts with now."""
    shown = []
    for step in eval_runs.CHALLENGER_STEPS:
        approved = gateway.approved_model(user_id, step)
        in_use = approved or model_steps.STEPS[step].models[0]
        shown.append(
            StepModel(
                step=step,
                label=model_steps.STEPS[step].label,
                model_name=model_rules.model_name(in_use),
                approved=approved is not None,
            )
        )
    return shown


@router.delete("/api/step-models/{step}")
def switch_back(step: str, user_id: UserId) -> list[StepModel]:
    """Go back to the step's default model, and check it with an Eval Run straight away."""
    with connect() as conn:
        removed = conn.execute(
            "DELETE FROM step_models WHERE user_id = %s AND step = %s", (user_id, step)
        ).rowcount
    if removed:
        eval_runs.start(user_id, eval_runs.Reason.MODEL_CHANGED)
    return get_step_models(user_id)

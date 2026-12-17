"""Caps: each person's monthly cap on paid model calls, and what counts towards it."""

from decimal import Decimal
from typing import Any
from uuid import UUID

from job_copilot.db import EVAL_USER_ID, SEEDED_USER_ID, connect

# The start of this calendar month in UTC, when every cap starts again.
MONTH_START = "date_trunc('month', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'"


def spenders(user_id: UUID) -> tuple[UUID, ...]:
    """Whose paid calls count towards a person's cap: the owner's covers evals too."""
    # ponytail: one owner in local mode; evals belong to whoever owns the install.
    return (user_id, EVAL_USER_ID) if user_id == SEEDED_USER_ID else (user_id,)


def _caps_for(user_id: UUID) -> tuple[UUID, ...]:
    """Each cap a person's paid call counts against: an eval call is held to the Eval Runs
    cap first, and to the owner's."""
    return (EVAL_USER_ID, SEEDED_USER_ID) if user_id == EVAL_USER_ID else (user_id,)


def cap_and_spent(conn: Any, user_id: UUID) -> tuple[Decimal, Decimal]:
    """A person's monthly cap, and this month's spending towards it."""
    row: Any = conn.execute(
        f"""SELECT u.monthly_cap_usd AS cap,
                   (SELECT COALESCE(SUM(c.cost_usd), 0) FROM model_calls c
                    WHERE c.user_id = ANY(%s) AND c.created_at >= {MONTH_START}) AS spent
            FROM users u WHERE u.id = %s""",
        (list(spenders(user_id)), user_id),
    ).fetchone()
    return Decimal(row["cap"]), Decimal(row["spent"])


def room(user_id: UUID) -> Decimal:
    """What a person's paid calls may still spend this month: the least left under any cap they
    count against. An estimate and the check before a call both read it, so they agree."""
    with connect() as conn:
        return min(
            cap - spent for cap, spent in (cap_and_spent(conn, c) for c in _caps_for(user_id))
        )


def over_cap(user_id: UUID, estimate: Decimal) -> bool:
    """Whether a paid call estimated at this would take any cap it counts against past it."""
    # ponytail: check then call, so the worker's threads (WORKER_THREADS, 3 by default) can
    # overshoot the cap by up to two calls' estimates each, as a Pack writes its resume and
    # cover letter at once; reserve spend under a lock if that ever matters.
    return estimate > room(user_id)

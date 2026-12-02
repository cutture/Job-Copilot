"""The Funnel, the Band table and Check-ins: how a person's search is working, counted from their
own records. Outcomes are self-reported, and an Application still waiting for one is counted
apart, never as a miss.
"""

from datetime import datetime
from typing import Any, get_args
from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel

from job_copilot.bands import Band
from job_copilot.db import UserId, connect

router = APIRouter()

# A Band's Interview result is judged only once this many Outcomes are reported for it.
JUDGE_AFTER = 30
# A Submitted Application with no Outcome this long asks the person whether they heard back.
CHECK_IN_DAYS = 14


class Stages(BaseModel):
    matches: int = 0
    # Applications: one is started by each click on Apply.
    apply_clicks: int = 0
    submitted: int = 0
    # Submitted Applications with an Outcome, and those still waiting for one.
    reported: int = 0
    waiting: int = 0
    # An Offer counts as an Interview too: the person got that far.
    interviews: int = 0
    offers: int = 0


class SourceStages(Stages):
    source: str


class BandRow(BaseModel):
    band: Band
    reported: int
    interviews: int
    waiting: int
    # Enough Outcomes are reported to read anything into the result.
    judged: bool


class Funnel(BaseModel):
    sources: list[SourceStages]
    total: Stages
    bands: list[BandRow]


# Each Application's stage, counted the same way by Source and by Band.
COUNTS = """count(*) AS apply_clicks,
            count(*) FILTER (WHERE a.submitted_at IS NOT NULL) AS submitted,
            count(*) FILTER (WHERE a.outcome IS NOT NULL) AS reported,
            count(*) FILTER (WHERE a.submitted_at IS NOT NULL AND a.outcome IS NULL) AS waiting,
            count(*) FILTER (WHERE a.outcome IN ('interview', 'offer')) AS interviews,
            count(*) FILTER (WHERE a.outcome = 'offer') AS offers"""


@router.get("/api/funnel")
def get_funnel(user_id: UserId) -> Funnel:
    with connect() as conn:
        matches = conn.execute(
            """SELECT p.source, count(*) AS matches FROM matches m
               JOIN job_postings p ON p.id = m.job_posting_id AND p.user_id = m.user_id
               WHERE m.user_id = %s GROUP BY p.source""",
            (user_id,),
        ).fetchall()
        applications = conn.execute(
            # By the posting's Source, as Matches are, so the two stages always line up.
            f"""SELECT p.source, {COUNTS} FROM applications a
                JOIN job_postings p ON p.id = a.job_posting_id AND p.user_id = a.user_id
                WHERE a.user_id = %s GROUP BY p.source""",
            (user_id,),
        ).fetchall()
        bands = {
            row["band"]: row
            for row in conn.execute(
                f"SELECT a.band, {COUNTS} FROM applications a WHERE a.user_id = %s GROUP BY a.band",
                (user_id,),
            ).fetchall()
        }
    rows: dict[str, dict[str, Any]] = {}
    for row in matches:
        rows.setdefault(row["source"], {})["matches"] = row["matches"]
    for row in applications:
        rows.setdefault(row["source"], {}).update({k: v for k, v in row.items() if k != "source"})
    sources = [SourceStages(source=source, **counts) for source, counts in sorted(rows.items())]
    total = Stages(
        **{field: sum(getattr(s, field) for s in sources) for field in Stages.model_fields}
    )
    return Funnel(
        sources=sources,
        total=total,
        bands=[_band_row(band, bands.get(band, {})) for band in get_args(Band)],
    )


def _band_row(band: Band, counts: dict[str, Any]) -> BandRow:
    reported = counts.get("reported", 0)
    return BandRow(
        band=band,
        reported=reported,
        interviews=counts.get("interviews", 0),
        waiting=counts.get("waiting", 0),
        judged=reported >= JUDGE_AFTER,
    )


class CheckIn(BaseModel):
    application_id: UUID
    title: str
    employer: str | None
    submitted_at: datetime


@router.get("/api/check-ins")
def get_check_ins(user_id: UserId) -> list[CheckIn]:
    """Submitted Applications with no Outcome after CHECK_IN_DAYS, oldest first. Reporting an
    Outcome, No response included, is what clears one."""
    with connect() as conn:
        rows = conn.execute(
            """SELECT a.id AS application_id, p.title, p.employer, a.submitted_at
               FROM applications a
               JOIN job_postings p ON p.id = a.job_posting_id AND p.user_id = a.user_id
               WHERE a.user_id = %s AND a.outcome IS NULL
                 AND a.submitted_at < now() - %s * interval '1 day'
               ORDER BY a.submitted_at""",
            (user_id, CHECK_IN_DAYS),
        ).fetchall()
    return [CheckIn(**row) for row in rows]

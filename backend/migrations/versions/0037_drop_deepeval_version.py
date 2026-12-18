"""Eval Runs stop recording a DeepEval version, since the label judge runs without DeepEval."""

from alembic import op

revision = "0037"
down_revision = "0036"


def upgrade() -> None:
    op.execute("ALTER TABLE eval_runs DROP COLUMN deepeval_version")


def downgrade() -> None:
    # The versions are gone, so the column comes back empty.
    op.execute("ALTER TABLE eval_runs ADD COLUMN deepeval_version text")

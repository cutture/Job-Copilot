"""Which prompts and Verification code each Eval Run checked."""

from alembic import op

revision = "0034"
down_revision = "0033"


def upgrade() -> None:
    # Runs before this are left NULL: what they checked wasn't recorded.
    op.execute("ALTER TABLE eval_runs ADD COLUMN fingerprint text")


def downgrade() -> None:
    op.execute("ALTER TABLE eval_runs DROP COLUMN fingerprint")

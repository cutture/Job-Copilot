"""How many ratings each search has queued, so a run stays within its limit."""

from alembic import op

revision = "0032"
down_revision = "0031"


def upgrade() -> None:
    op.execute("ALTER TABLE searches ADD COLUMN ratings_queued integer NOT NULL DEFAULT 0")


def downgrade() -> None:
    op.execute("ALTER TABLE searches DROP COLUMN ratings_queued")

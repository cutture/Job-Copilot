"""Nearby: postings in the same state or region as a chosen place, at most two per search."""

from alembic import op

revision = "0029"
down_revision = "0028"


def upgrade() -> None:
    op.execute(
        """
        -- The search that added a posting, so each search shows at most two Nearby ones;
        -- NULL for pasted postings.
        ALTER TABLE job_postings
            ADD COLUMN search_id bigint REFERENCES searches (id) ON DELETE SET NULL,
            ADD COLUMN nearby boolean NOT NULL DEFAULT false;
        """
    )


def downgrade() -> None:
    op.execute("ALTER TABLE job_postings DROP COLUMN nearby, DROP COLUMN search_id;")

"""What changed on the Profile since a Match was rated: Evidence added, deleted, or both."""

from alembic import op

revision = "0033"
down_revision = "0032"


def upgrade() -> None:
    # Matches marked before this are left NULL: what changed wasn't recorded.
    op.execute(
        """ALTER TABLE matches ADD COLUMN profile_change text
           CHECK (profile_change IN ('added', 'deleted', 'both'))"""
    )


def downgrade() -> None:
    op.execute("ALTER TABLE matches DROP COLUMN profile_change")

"""Model calls by Application, so the Applications list sums each one's cost quickly."""

from alembic import op

revision = "0036"
down_revision = "0035"


def upgrade() -> None:
    op.execute("CREATE INDEX model_calls_application ON model_calls (application_id)")


def downgrade() -> None:
    op.execute("DROP INDEX model_calls_application")

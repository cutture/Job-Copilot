"""Public GitHub repositories as Evidence."""

from alembic import op

revision = "0031"
down_revision = "0030"


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE evidence DROP CONSTRAINT evidence_origin_check;
        ALTER TABLE evidence ADD CONSTRAINT evidence_origin_check
            CHECK (origin IN ('resume', 'self_reported', 'github'));
        -- The repository a GitHub item came from, as owner/name, so a refresh adds each once.
        ALTER TABLE evidence ADD COLUMN github_repo text;
        CREATE UNIQUE INDEX evidence_github_repo ON evidence (user_id, github_repo)
            WHERE github_repo IS NOT NULL;
        ALTER TABLE profiles
            ADD COLUMN github_username text,
            -- Repositories whose item the person deleted, so a refresh never adds them back.
            ADD COLUMN github_skipped text[] NOT NULL DEFAULT '{}';
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE profiles DROP COLUMN github_skipped, DROP COLUMN github_username;
        DELETE FROM evidence WHERE origin = 'github';
        DROP INDEX evidence_github_repo;
        ALTER TABLE evidence DROP COLUMN github_repo;
        ALTER TABLE evidence DROP CONSTRAINT evidence_origin_check;
        ALTER TABLE evidence ADD CONSTRAINT evidence_origin_check
            CHECK (origin IN ('resume', 'self_reported'));
        """
    )

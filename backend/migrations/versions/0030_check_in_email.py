"""Check-in email: opt-in reminders through the person's own SMTP account."""

from alembic import op

revision = "0030"
down_revision = "0029"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE check_in_email (
            user_id uuid PRIMARY KEY REFERENCES users (id),
            enabled boolean NOT NULL DEFAULT false,
            -- Sender and recipient both: email only ever goes to the person themselves.
            address text,
            host text,
            port integer,
            username text,
            -- Encrypted with CHECK_IN_EMAIL_KEY from .env, which never sits in the database.
            password_encrypted bytea,
            unsubscribe_token text NOT NULL,
            -- The offer shown on first marking an Application as Submitted was answered.
            offer_answered boolean NOT NULL DEFAULT false,
            last_sent_at timestamptz
        );
        -- Each Application is in at most one Check-in email.
        ALTER TABLE applications ADD COLUMN check_in_emailed_at timestamptz;
        """
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE applications DROP COLUMN check_in_emailed_at; DROP TABLE check_in_email;"
    )

import os
from contextlib import AbstractContextManager
from functools import cache
from typing import Annotated
from uuid import UUID

import psycopg
from fastapi import Depends
from psycopg.rows import DictRow, dict_row
from psycopg_pool import ConnectionPool

SEEDED_USER_ID = UUID("00000000-0000-0000-0000-000000000001")
# The invented person Eval Cases run as. Their spending counts towards the owner's cap.
EVAL_USER_ID = UUID("00000000-0000-0000-0000-00000000e7a1")


@cache
def _pool() -> ConnectionPool[psycopg.Connection[DictRow]]:
    # Opened on first use, so DATABASE_URL can be set first. Each connection is checked as it's
    # handed out, so one dropped by a database restart is replaced rather than failing a request.
    return ConnectionPool(
        os.environ["DATABASE_URL"],
        connection_class=psycopg.Connection[DictRow],
        kwargs={"row_factory": dict_row},
        min_size=1,
        max_size=20,
        check=ConnectionPool.check_connection,
    )


def connect() -> AbstractContextManager[psycopg.Connection[DictRow]]:
    """A connection from the pool for one `with` block: committed at its end, rolled back on an
    error, as a fresh connection was."""
    return _pool().connection()


def current_user_id() -> UUID:
    # The app runs on one computer for one person, so there is no login.
    return SEEDED_USER_ID


UserId = Annotated[UUID, Depends(current_user_id)]

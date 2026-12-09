"""Each owned table is written by its one module, so its rules stay in one place. Reads are free."""

import re

from tests.test_every_query_filters_user_id import SOURCE, sql_strings

# The table, and the module that alone may INSERT, UPDATE or DELETE its rows.
OWNERS = {"jobs": "jobs"}


def writes(sql: str) -> set[str]:
    return set(re.findall(r"\b(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+(\w+)", sql))


def test_the_check_finds_writes_but_not_reads() -> None:
    assert writes("DELETE FROM jobs USING (SELECT j.id FROM jobs j) c WHERE jobs.id = c.id") == {
        "jobs"
    }
    assert writes("INSERT INTO jobs AS j (user_id) VALUES (%s)") == {"jobs"}
    assert writes("UPDATE matches SET band = 'x' WHERE user_id = %s") == {"matches"}
    assert writes("SELECT 1 FROM jobs j WHERE j.user_id = %s") == set()


def test_only_its_owner_writes_an_owned_table() -> None:
    failures = [
        f"{path.name}:{line} writes {table}"
        for path in sorted(SOURCE.glob("*.py"))
        for line, sql in sql_strings(path)
        for table in writes(sql) & OWNERS.keys()
        if path.stem != OWNERS[table]
    ]
    assert failures == []

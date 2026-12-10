"""Each owned table is written by its one module, so its rules stay in one place. Reads are free."""

import re

from tests.test_every_query_filters_user_id import SOURCE, sql_strings

# The table, and the module that alone may INSERT, UPDATE or DELETE its rows.
OWNERS = {
    "jobs": "jobs",
    "application_packs": "pack_versions",
    "eval_runs": "eval_runs",
    "eval_results": "eval_runs",
}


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


# Columns one module alone may set, in a table others write too: the column, and its module.
COLUMN_OWNERS = {"profile_changed": "evidence_changes", "profile_change": "evidence_changes"}


def sets(source: str) -> set[str]:
    """Owned columns a module's source assigns. Read from the whole source, not each statement,
    so a fragment joined into a statement with + is caught too. SET columns can't be qualified,
    so a comparison written m.profile_changed = true isn't an assignment."""
    names = "|".join(COLUMN_OWNERS)
    return set(re.findall(rf"(?<![.\w])({names})\s*=(?!=)", source))


def test_the_check_finds_assigned_columns_but_not_compared_ones() -> None:
    assert sets("UPDATE matches m SET profile_changed = true WHERE m.profile_change = 'x'") == {
        "profile_changed"
    }
    # A fragment joined into a statement elsewhere.
    assert sets('"rated_at = now(), " + "profile_change = NULL" + guard') == {"profile_change"}
    assert sets("SELECT 1 FROM matches m WHERE m.profile_changed = true") == set()
    # A model's field isn't a column being set.
    assert sets("    profile_changed: bool = False") == set()


def test_only_its_owner_sets_an_owned_column() -> None:
    failures = [
        f"{path.name} sets {column}"
        for path in sorted(SOURCE.glob("*.py"))
        for column in sets(path.read_text(encoding="utf-8"))
        if path.stem != COLUMN_OWNERS[column]
    ]
    assert failures == []


# A column one module alone may set, in a table others write too: (table, column), and module.
# Read per statement, as "status" is a column of several tables.
STATEMENT_COLUMN_OWNERS = {("job_postings", "status"): "postings"}


def sets_column(sql: str, table: str, column: str) -> bool:
    """Whether a statement writing the table assigns the column, or inserts a value for it.

    Only a SET list is read for assignments, so a WHERE comparison isn't one. Each statement
    is read on its own, so a fragment joined into one with + isn't seen."""
    if table not in writes(sql):
        return False
    set_list = re.search(r"\bSET\b(.*?)(?:\bWHERE\b|\bRETURNING\b|$)", sql, re.S | re.I)
    assigned = set_list and re.search(rf"(?<![.\w]){column}\s*=(?!=)", set_list.group(1))
    inserted = re.search(rf"INSERT\s+INTO\s+{table}\b[^(]*\([^)]*\b{column}\b", sql)
    return bool(assigned or inserted)


def test_the_check_finds_a_tables_column_set_or_inserted() -> None:
    assert sets_column(
        "UPDATE job_postings SET status = 'x' WHERE id = %s", "job_postings", "status"
    )
    assert sets_column(
        "INSERT INTO job_postings (user_id, status) VALUES (%s, %s)", "job_postings", "status"
    )
    assert not sets_column("UPDATE application_packs SET status = 'x'", "job_postings", "status")
    assert not sets_column("UPDATE job_postings SET expired_at = now()", "job_postings", "status")
    assert not sets_column(
        "UPDATE job_postings SET expired_at = now() WHERE status = ANY(%s)",
        "job_postings",
        "status",
    )
    assert not sets_column(
        "SELECT 1 FROM job_postings p WHERE p.status = 'x'", "job_postings", "status"
    )


def test_only_its_owner_sets_an_owned_column_of_a_table() -> None:
    failures = [
        f"{path.name}:{line} sets {table}.{column}"
        for path in sorted(SOURCE.glob("*.py"))
        for line, sql in sql_strings(path)
        for (table, column), owner in STATEMENT_COLUMN_OWNERS.items()
        if sets_column(sql, table, column) and path.stem != owner
    ]
    assert failures == []

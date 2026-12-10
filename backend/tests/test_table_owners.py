"""Each owned table is written by its one module, so its rules stay in one place. Reads are free."""

import re

from tests.test_every_query_filters_user_id import SOURCE, sql_strings

# The table, and the module that alone may INSERT, UPDATE or DELETE its rows.
OWNERS = {"jobs": "jobs", "application_packs": "pack_versions"}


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

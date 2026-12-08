"""CODING_STANDARDS: every query filters on user_id, and so does every join and subquery between
a person's tables, even when an ownership check ran first. Reads the SQL in job_copilot."""

import ast
import importlib
import pathlib
import re

import psycopg

from tests.conftest import TEST_DB

SOURCE = pathlib.Path(__file__).parent.parent / "job_copilot"
STATEMENT = re.compile(r"\s*(?:SELECT|INSERT|UPDATE|DELETE|WITH)\b")
# A table after FROM, JOIN, UPDATE, INTO or USING, and its alias if it has one.
# ponytail: a pattern, not a parser; "FROM a, b" comma joins aren't read.
REFERENCE = re.compile(r"\b(?:FROM|JOIN|UPDATE|INTO|USING)\s+(\w+)(?:\s+(?:AS\s+)?([a-z_]\w*))?")
NOT_ALIASES = {"as", "do", "on", "set", "where", "using", "values", "returning"}
# A statement that means to read everyone's rows says so in a comment.
EVERY_PERSON = "-- Every person's"


def persons_tables() -> set[str]:
    with psycopg.connect(TEST_DB) as conn:
        rows = conn.execute(
            """SELECT table_name FROM information_schema.columns
               WHERE column_name = 'user_id' AND table_schema = 'public'"""
        ).fetchall()
    return {row[0] for row in rows}


def sql_strings(path: pathlib.Path) -> list[tuple[int, str]]:
    """Each SQL string in a module, with the module's constants put into its f-strings."""
    module = importlib.import_module(f"job_copilot.{path.stem}")
    tree = ast.parse(path.read_text(encoding="utf-8"))
    parts = {id(v) for n in ast.walk(tree) if isinstance(n, ast.JoinedStr) for v in n.values}
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in parts:
            found.append((node.lineno, node.value))
        elif isinstance(node, ast.JoinedStr):
            text = ""
            for value in node.values:
                if isinstance(value, ast.Constant):
                    text += str(value.value)
                elif isinstance(value, ast.FormattedValue) and isinstance(value.value, ast.Name):
                    constant = getattr(module, value.value.id, None)
                    text += constant if isinstance(constant, str) else "{}"
                else:
                    text += "{}"
            found.append((node.lineno, text))
    return [(line, text) for line, text in found if STATEMENT.match(text)]


def unfiltered(sql: str, tables: set[str]) -> list[str]:
    """The person's tables a statement reads or writes without a user_id condition."""
    if EVERY_PERSON in sql:
        return []
    references = [(t, a) for t, a in REFERENCE.findall(sql) if t in tables]
    # An INSERT names user_id in its column list.
    inserted = set(re.findall(r"\bINTO\s+(\w+)\s*\([^)]*\buser_id\b", sql))
    missing = []
    for table, alias in references:
        if table in inserted:
            continue
        name = alias if alias and alias not in NOT_ALIASES else table
        if re.search(rf"\b(?:{name}|{table})\.user_id\b", sql):
            continue
        if len(references) == 1 and re.search(r"\buser_id\b", sql):
            continue
        missing.append(table)
    return missing


def test_the_check_catches_a_subquery_without_user_id() -> None:
    tables = {"matches", "job_postings"}
    bad = """SELECT p.id FROM job_postings p WHERE p.user_id = %s
             AND NOT EXISTS (SELECT 1 FROM matches m WHERE m.job_posting_id = p.id)"""
    assert unfiltered(bad, tables) == ["matches"]
    assert unfiltered(bad.replace("p.id)", "p.id AND m.user_id = p.user_id)"), tables) == []
    assert unfiltered("UPDATE matches SET band = 'x' WHERE id = %s", tables) == ["matches"]


def test_every_query_filters_on_the_persons_user_id() -> None:
    tables = persons_tables()
    failures = [
        f"{path.name}:{line} {table}"
        for path in sorted(SOURCE.glob("*.py"))
        for line, sql in sql_strings(path)
        for table in unfiltered(sql, tables)
    ]
    assert failures == []

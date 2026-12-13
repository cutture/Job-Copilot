"""CODING_STANDARDS: every query filters on user_id, and so does every join and subquery between
a person's tables, even when an ownership check ran first. Reads the SQL in job_copilot."""

import ast
import importlib
import pathlib
import re
from types import ModuleType

import psycopg

from tests.conftest import TEST_DB

SOURCE = pathlib.Path(__file__).parent.parent / "job_copilot"
STATEMENT = re.compile(r"\s*(?:SELECT|INSERT|UPDATE|DELETE|WITH)\b")
# A table after FROM, JOIN, UPDATE, INTO or USING, and its alias if it has one.
# ponytail: a pattern, not a parser. It reads upper-case SQL with unquoted names, as this repo
# writes it; comma joins ("FROM a, b") and local variables put into f-strings aren't read.
REFERENCE = re.compile(r"\b(?:FROM|JOIN|UPDATE|INTO|USING)\s+(\w+)(?:\s+(?:AS\s+)?([a-z_]\w*))?")
NOT_ALIASES = {"as", "do", "on", "set", "where", "using", "values", "returning"}
# The only statements meant to cover everyone's rows, each with why.
EVERYONES = {
    "DELETE FROM jobs WHERE claimed_at IS NOT NULL": "at start, no worker runs anyone's jobs",
    "SELECT 1 FROM jobs LIMIT 1": "a test's threads stop once nobody's work is left",
    "SELECT 1 FROM jobs WHERE kind = %s AND claimed_at IS NOT NULL LIMIT 1": (
        "Eval Cases run one at a time, whoever's they are"
    ),
}


def persons_tables() -> set[str]:
    with psycopg.connect(TEST_DB) as conn:
        rows = conn.execute(
            """SELECT table_name FROM information_schema.columns
               WHERE column_name = 'user_id' AND table_schema = 'public'"""
        ).fetchall()
    return {row[0] for row in rows}


def _named(module: ModuleType, node: ast.expr) -> object:
    """What a name such as LATEST_PACK or rating.RESCORING means in the module."""
    if isinstance(node, ast.Name):
        return getattr(module, node.id, None)
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        return getattr(getattr(module, node.value.id, None), node.attr, None)
    return None


def _constant(module: ModuleType, node: ast.expr) -> str:
    """A module constant put into an f-string, such as {LATEST_PACK} or {rating.RESCORING}, or a
    fragment called with text only, such as {has_application("p.id", "p.user_id")}."""
    value = _named(module, node)
    if isinstance(node, ast.Call) and not node.keywords:
        fragment = _named(module, node.func)
        texts = [a.value for a in node.args if isinstance(a, ast.Constant)]
        if callable(fragment) and len(texts) == len(node.args):
            value = fragment(*texts)
    return value if isinstance(value, str) else "{}"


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
            text = "".join(
                str(v.value)
                if isinstance(v, ast.Constant)
                else _constant(module, v.value)
                if isinstance(v, ast.FormattedValue)
                else "{}"
                for v in node.values
            )
            found.append((node.lineno, text))
    return [(line, text) for line, text in found if STATEMENT.match(text)]


def _compared(column: str, sql: str) -> bool:
    """Whether the column is compared, so a SELECT list or IS NOT NULL doesn't count."""
    return bool(re.search(rf"{column}\s*(?:=|\bIN\b)|=\s*{column}", sql))


def unfiltered(sql: str, tables: set[str]) -> list[str]:
    """The person's tables a statement reads or writes without a user_id condition."""
    references = [(t, a) for t, a in REFERENCE.findall(sql) if t in tables]
    # An INSERT names user_id in its column list.
    inserted = set(re.findall(r"\bINTO\s+(\w+)(?:\s+AS\s+\w+)?\s*\([^)]*\buser_id\b", sql))
    missing = []
    for table, alias in references:
        if table in inserted:
            continue
        name = alias if alias and alias not in NOT_ALIASES else table
        if _compared(rf"\b(?:{name}|{table})\.user_id\b", sql):
            continue
        # A bare user_id is unambiguous only when one of the person's tables is named.
        if len(references) == 1 and _compared(r"(?<!\.)\buser_id\b", sql):
            continue
        missing.append(table)
    return missing


def test_the_check_catches_a_query_without_a_user_id_condition() -> None:
    tables = {"matches", "job_postings"}
    bad = """SELECT p.id FROM job_postings p WHERE p.user_id = %s
             AND NOT EXISTS (SELECT 1 FROM matches m WHERE m.job_posting_id = p.id)"""
    assert unfiltered(bad, tables) == ["matches"]
    assert unfiltered(bad.replace("p.id)", "p.id AND m.user_id = p.user_id)"), tables) == []
    assert unfiltered("UPDATE matches SET band = 'x' WHERE id = %s", tables) == ["matches"]
    # A bare user_id counts for one table, but only when it's compared.
    assert unfiltered("DELETE FROM matches m WHERE user_id = %s", tables) == []
    assert unfiltered("SELECT user_id FROM matches WHERE id = %s", tables) == ["matches"]
    assert unfiltered("SELECT 1 FROM matches m WHERE m.user_id IS NOT NULL", tables) == ["matches"]
    assert unfiltered("SELECT 1 FROM matches WHERE user_id IN (%s)", tables) == []
    # An INSERT says whose row it is in its column list.
    assert unfiltered("INSERT INTO matches (user_id, band) VALUES (%s, %s)", tables) == []
    assert unfiltered("INSERT INTO matches AS m (user_id) VALUES (%s)", tables) == []
    assert unfiltered("INSERT INTO matches (band) VALUES (%s)", tables) == ["matches"]


def test_the_check_reads_a_fragment_called_inside_a_query() -> None:
    # Retention calls applied.has_application inside its query; its subquery must be read too.
    queries = [sql for _, sql in sql_strings(SOURCE / "retention.py")]
    assert any("FROM applications a" in sql and "a.user_id = p.user_id" in sql for sql in queries)


def test_every_query_filters_on_the_persons_user_id() -> None:
    tables = persons_tables()
    failures = [
        f"{path.name}:{line} {table}"
        for path in sorted(SOURCE.glob("*.py"))
        for line, sql in sql_strings(path)
        if sql not in EVERYONES
        for table in unfiltered(sql, tables)
    ]
    assert failures == []

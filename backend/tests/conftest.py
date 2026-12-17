import json
import os
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from job_copilot import gateway, jobs, tracing, worker

TEST_DB = os.environ.get(
    "TEST_DATABASE_URL", "postgresql://postgres:test@127.0.0.1:55432/job_copilot_test"
)
os.environ["DATABASE_URL"] = TEST_DB

BACKEND = Path(__file__).resolve().parent.parent
# A second person, for checking one never sees the other's rows.
OTHER = UUID("00000000-0000-0000-0000-000000000002")

real_call_provider = gateway.call_provider
real_send_trace = tracing.send_trace
# LiteLLM loads .env as it's imported, so it's imported now: each test then clears and sets keys
# after it, and never runs with the real ones.
gateway.load_provider_library()


@pytest.fixture(scope="session", autouse=True)
def migrated() -> None:
    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        conn.execute("DROP SCHEMA public CASCADE")
        conn.execute("CREATE SCHEMA public")
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND / "migrations"))
    command.upgrade(config, "head")


@pytest.fixture(autouse=True)
def clean(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "LANGFUSE_PUBLIC_KEY",
        "LANGFUSE_SECRET_KEY",
        "LANGFUSE_HOST",
        "CLOUDFLARE_ACCOUNT_ID",
        "CLOUDFLARE_API_KEY",
        "GEMINI_API_KEY",
        "OPENROUTER_API_KEY",
        "MISTRAL_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)
    # Invented keys, so every provider counts as set up; tests remove one to go without it.
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-anthropic-key")
    monkeypatch.setenv("GROQ_API_KEY", "test-groq-key")
    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        conn.execute(
            "TRUNCATE jobs, application_packs, applications, matches, deleted_postings, "
            "job_postings, watchlist, searches, model_calls, evidence, profiles, trace_deletions, "
            "eval_results, eval_runs, step_models, dismissed_recommendations, step_pauses, "
            "keep_decisions, form_answers, check_in_email"
        )
        conn.execute(
            """UPDATE users SET groq_zdr_confirmed = false, paid_unavailable_until = NULL,
                                paid_unavailable_reason = NULL"""
        )


def task_of(messages: list[dict[str, str]]) -> str | None:
    """The "task" a request's user message names, or None when it isn't such a request."""
    try:
        task = json.loads(messages[-1]["content"]).get("task")
    except (json.JSONDecodeError, AttributeError):
        return None
    return task if isinstance(task, str) else None


def run_worker() -> None:
    while worker.run_once():
        pass


@dataclass
class FakeProvider:
    """Stands in for model providers and records everything it receives."""

    text: str = "Fake model answer"
    input_tokens: int = 10
    output_tokens: int = 5
    error: Exception | None = None
    # Errors for particular models, or for every model on a Model step, such as "rating".
    errors: dict[str, Exception] = field(default_factory=dict)
    received: list[dict[str, Any]] = field(default_factory=list)
    # Answers for particular models, when a test is about which model answers.
    answers: dict[str, str] = field(default_factory=dict)
    # Answers by Model step, such as "rating", for any model on its Fallback List.
    steps: dict[str, str] = field(default_factory=dict)
    # Answers for a request whose user message is JSON naming this "task".
    tasks: dict[str, str] = field(default_factory=dict)
    # Run inside each model call, for what happens while a model is answering.
    during: Callable[[], None] | None = None


@pytest.fixture(autouse=True)
def provider(monkeypatch: pytest.MonkeyPatch) -> FakeProvider:
    fake = FakeProvider()

    def call(
        model: str, messages: list[dict[str, str]], max_tokens: int, step: str
    ) -> gateway.ProviderAnswer:
        fake.received.append(
            {"model": model, "step": step, "messages": messages, "max_tokens": max_tokens}
        )
        if fake.during:
            fake.during()
        if fake.error:
            raise fake.error
        if model in fake.errors or step in fake.errors:
            raise fake.errors.get(model) or fake.errors[step]
        text = fake.answers.get(model, fake.steps.get(step, fake.text))
        task = task_of(messages)
        text = fake.tasks.get(task, text) if task else text
        return gateway.ProviderAnswer(text, fake.input_tokens, fake.output_tokens)

    monkeypatch.setattr(gateway, "call_provider", call)
    return fake


@pytest.fixture(autouse=True)
def no_search_day_evals(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """A search queues the day's Eval Runs for real; only tests marked for it run their cases,
    so a test that searches and drains the queue doesn't run every case as well."""
    if request.node.get_closest_marker("search_day_evals") is None:
        # The case does nothing, but its run still finishes, as after any case.
        skipped = worker.HANDLERS[jobs.EVAL_CASE]._replace(
            work=lambda *args: None, failed=lambda *args: None
        )
        monkeypatch.setitem(worker.HANDLERS, jobs.EVAL_CASE, skipped)


@pytest.fixture(autouse=True)
def traces(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    sent: list[dict[str, Any]] = []

    def record(settings: tracing.TraceSettings, event: dict[str, Any]) -> None:
        sent.append({"host": settings.host, **event})

    monkeypatch.setattr(tracing, "send_trace", record)
    return sent


@pytest.fixture
def client() -> Iterator[TestClient]:
    from job_copilot.api import app

    with TestClient(app) as test_client:
        yield test_client

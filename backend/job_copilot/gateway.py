"""The only route to any model. Prompts and answers are never logged or traced."""

import json
import logging
import os
import re
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from enum import Enum
from types import MappingProxyType
from typing import Any, Literal, NamedTuple
from uuid import UUID, uuid4

import httpx

from job_copilot.db import EVAL_USER_ID, SEEDED_USER_ID, connect

log = logging.getLogger(__name__)

# litellm would download its price list as it loads; the app prices calls itself, so it never
# needs that request. Set before litellm is first imported, in any process.
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

CALL_TIMEOUT_SECONDS = 60
TRACE_TIMEOUT_SECONDS = 5
# A deletion isn't on any model call's path, so it may wait longer.
TRACE_DELETION_TIMEOUT_SECONDS = 10
PER_TOKEN = Decimal("0.000001")
_CHARS_PER_TOKEN_ESTIMATE = 3


def _tokens_of(chars: int) -> int:
    """A request's tokens, estimated from its characters."""
    return chars // _CHARS_PER_TOKEN_ESTIMATE + 1


NOT_RECORDED = "Not recorded: Job Copilot never sends prompt or answer text"
# Free tiers limit tokens per minute, so a rate-limited model is asked again after waiting,
# across about a minute, before the next model on the list.
RATE_LIMIT_TRIES = 3
# A model step pauses after its whole Fallback List fails this many times in a row, for a while.
PAUSE_AFTER_FAILURES = 3
PAUSE_MINUTES = 30
RATE_LIMIT_WAIT_SECONDS = 30.0


class DataClass(Enum):
    POSTING = "posting"
    PERSONAL = "personal"


@dataclass(frozen=True)
class ModelRule:
    data_classes: frozenset[DataClass]
    input_usd_per_million: Decimal = Decimal(0)
    output_usd_per_million: Decimal = Decimal(0)
    # Its terms allow training on what it receives: posting text only, contact details stripped.
    may_train: bool = False


HAIKU = "anthropic/claude-haiku-5-5"
SONNET = "anthropic/claude-sonnet-5-5"
GROQ_POSTING = "groq/openai/gpt-oss-20b"
CLOUDFLARE_POSTING = "cloudflare/@cf/openai/gpt-oss-20b"
GROQ_PERSONAL = "groq/openai/gpt-oss-120b"
CLOUDFLARE_PERSONAL = "cloudflare/@cf/openai/gpt-oss-120b"
POSTING_AND_PERSONAL = frozenset({DataClass.POSTING, DataClass.PERSONAL})
# Free models whose terms allow training, checked live as research/free-backup-models.md says.
GEMINI_POSTING = "gemini/gemini-3.5-flash-lite"
OPENROUTER_POSTING = "openrouter/nvidia/nemotron-3.5-super-vl:free"
MISTRAL_POSTING = "mistral/mistral-small-2603"
MAY_TRAIN = ModelRule(frozenset({DataClass.POSTING}), may_train=True)

# Only models listed here can be called. Re-check prices and terms before adding one. Personal
# data goes only to models whose terms rule out training on it: never add one that may train.
_MODELS = {
    GROQ_POSTING: ModelRule(frozenset({DataClass.POSTING})),
    CLOUDFLARE_POSTING: ModelRule(frozenset({DataClass.POSTING})),
    HAIKU: ModelRule(POSTING_AND_PERSONAL, Decimal("0.10"), Decimal("0.50")),
    # A Challenger the owner runs by hand: 20 times Haiku's price.
    SONNET: ModelRule(POSTING_AND_PERSONAL, Decimal("2.00"), Decimal("10.00")),
    # Groq production models with Zero Data Retention on, which the person confirms on Settings.
    GROQ_PERSONAL: ModelRule(POSTING_AND_PERSONAL),
    # Plain Workers AI inference, never through Cloudflare AI Gateway, which can log requests.
    CLOUDFLARE_PERSONAL: ModelRule(POSTING_AND_PERSONAL),
    # Free tiers whose terms allow training: posting text only, and never an opt-in to more.
    GEMINI_POSTING: MAY_TRAIN,
    OPENROUTER_POSTING: MAY_TRAIN,
    MISTRAL_POSTING: MAY_TRAIN,
}
if any(r.may_train and DataClass.PERSONAL in r.data_classes for r in _MODELS.values()):
    raise RuntimeError("A model that may train on data is listed for personal data")

# How a model is named to the person, on a Pack and the Eval Runs page.
MODEL_NAMES = {
    GROQ_POSTING: "Groq gpt-oss-20b (free)",
    CLOUDFLARE_POSTING: "Cloudflare gpt-oss-20b (free)",
    HAIKU: "Claude Haiku 5.5",
    SONNET: "Claude Sonnet 5.5",
    GROQ_PERSONAL: "Groq gpt-oss-120b (free)",
    CLOUDFLARE_PERSONAL: "Cloudflare gpt-oss-120b (free)",
    GEMINI_POSTING: "Gemini 3.5 Flash-Lite (free)",
    OPENROUTER_POSTING: "OpenRouter Nemotron 3.5 Super (free)",
    MISTRAL_POSTING: "Mistral Small (free)",
}

# Each provider that may receive personal data, by name, with its data policy.
DATA_POLICIES = {
    "anthropic": ("Anthropic", "https://privacy.claude.com/"),
    "groq": ("Groq", "https://console.groq.com/docs/your-data"),
    "cloudflare": ("Cloudflare", "https://developers.cloudflare.com/workers-ai/platform/privacy/"),
}

# Fallback Lists: each step tries these in order and uses the first that can take the call.
PERSONAL_MODELS = (HAIKU, GROQ_PERSONAL, CLOUDFLARE_PERSONAL)
POSTING_MODELS = (
    GROQ_POSTING,
    CLOUDFLARE_POSTING,
    GEMINI_POSTING,
    OPENROUTER_POSTING,
    MISTRAL_POSTING,
)
# Labels on an Eval Case that writes a Pack.
PACK_CASE_LABELS = frozenset({"not_in_resume", "not_in_pack", "in_pack"})


@dataclass(frozen=True)
class ModelStep:
    """Everything that makes one model step differ from another."""

    label: str
    data_class: DataClass
    models: tuple[str, ...]
    # Its calls share one model, so approving or challenging the step covers them all.
    calls: frozenset[str]
    # Eval Cases with any of cases_with reach it, else those with none of cases_without.
    cases_with: frozenset[str] = frozenset()
    cases_without: frozenset[str] = frozenset()
    # A Challenger that stops after this step can't be judged on labels it never reaches.
    judged_on: frozenset[str] | None = None
    # True where higher is better; a step without scores gets no Challenger.
    scores: Mapping[str, bool] = field(default_factory=lambda: MappingProxyType({}))
    # A Challenger must win here, not on any score, where one score matters most.
    must_win_on: str | None = None


STEPS = {
    "filter": ModelStep(
        "Filter",
        DataClass.POSTING,
        POSTING_MODELS,
        frozenset({"filter"}),
        cases_with=frozenset({"passes"}),
        scores=MappingProxyType({"Filter decisions right": True}),
    ),
    "evidence": ModelStep(
        "Reading the resume", DataClass.PERSONAL, PERSONAL_MODELS, frozenset({"resume_evidence"})
    ),
    "rating": ModelStep(
        "Rating Matches",
        DataClass.PERSONAL,
        PERSONAL_MODELS,
        # A Rescore judges with the rating's model.
        frozenset({"rating", "rescore"}),
        # Filter-only cases never rate.
        cases_without=frozenset({"passes"}),
        judged_on=frozenset({"band", "hard_blocker", "requirements"}),
        scores=MappingProxyType({"Exact Band": True, "Requirement Results": True}),
    ),
    "pack": ModelStep(
        "Writing Application Packs",
        DataClass.PERSONAL,
        PERSONAL_MODELS,
        # Form answers are written like the Pack, by its model.
        frozenset({"pack_resume", "pack_cover_letter", "form_answers"}),
        cases_with=PACK_CASE_LABELS,
        scores=MappingProxyType({"Writer invention rate": False, "Stretched Claims": False}),
    ),
    "verification": ModelStep(
        "Verification",
        DataClass.PERSONAL,
        PERSONAL_MODELS,
        # Check again on one Removed Claim is counted apart from writing Packs.
        frozenset({"pack_verification", "pack_check_again"}),
        cases_with=PACK_CASE_LABELS,
        scores=MappingProxyType({"Traps caught": True, "Wrong removals": False}),
        must_win_on="Traps caught",
    ),
}
if any(s.data_class not in _MODELS[m].data_classes for s in STEPS.values() for m in s.models):
    raise RuntimeError("A model step's Fallback List holds a model that may not take its data")


# Which model step each call belongs to.
STEP_OF = {call: name for name, step in STEPS.items() for call in step.calls}


def step_label(step: str) -> str:
    return STEPS[step].label if step in STEPS else step


def model_step(call: str) -> str:
    """The Model step a call is made on, such as "rating" for a Rescore."""
    return STEP_OF.get(call, call)


def step_for(call: str) -> ModelStep:
    return STEPS[model_step(call)]


class Challenger(NamedTuple):
    """A model tried on one model step."""

    step: str
    model: str


# The Challenger a run is trying; calls for its step use it alone.
_challenger: ContextVar[Challenger | None] = ContextVar("challenger", default=None)
# Where calls record the model each step used, while an Eval Case runs.
_used: ContextVar[dict[str, str] | None] = ContextVar("used", default=None)


@contextmanager
def challenging(challenger: Challenger) -> Iterator[None]:
    """Run one step on one model, with no Fallback List, as a Challenger run does."""
    token = _challenger.set(challenger)
    try:
        yield
    finally:
        _challenger.reset(token)


def active_challenger() -> Challenger | None:
    return _challenger.get()


@contextmanager
def recording_models() -> Iterator[dict[str, str]]:
    """Record the model each step used for the calls made inside."""
    used: dict[str, str] = {}
    token = _used.set(used)
    try:
        yield used
    finally:
        _used.reset(token)


# The settings each provider needs; a provider without them is skipped.
PROVIDER_KEYS = {
    "anthropic": ("ANTHROPIC_API_KEY",),
    "groq": ("GROQ_API_KEY",),
    "cloudflare": ("CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_API_KEY"),
    "gemini": ("GEMINI_API_KEY",),
    "openrouter": ("OPENROUTER_API_KEY",),
    "mistral": ("MISTRAL_API_KEY",),
}


class GatewayError(Exception):
    """Messages never contain prompt or answer text."""


class NotEligible(GatewayError):
    pass


class CapReached(GatewayError):
    pass


# Why no model could answer. Rate limits and timeouts pass, so they're worth trying again soon.
Reason = Literal[
    "rate_limited", "timed_out", "out_of_credit", "empty_answer", "paused", "cap", "failed"
]
TEMPORARY: tuple[Reason, ...] = ("rate_limited", "timed_out")


class ModelUnavailable(GatewayError):
    def __init__(
        self, message: str, reason: Reason = "failed", out_of_credit: bool | None = None
    ) -> None:
        super().__init__(message)
        self.reason: Reason = reason
        # The provider refused the key or the account has no credit, so retrying won't help today.
        # Kept apart from the reason: a rate limit can say the credit ran out too.
        self.out_of_credit = reason == "out_of_credit" if out_of_credit is None else out_of_credit

    @property
    def worth_retrying(self) -> bool:
        return self.reason in TEMPORARY

    @property
    def rate_limited(self) -> bool:
        return self.reason == "rate_limited"


class StepPaused(ModelUnavailable):
    """The model step failed too often in a row, so it waits a while before trying again."""

    def __init__(self, message: str) -> None:
        super().__init__(message, "paused")


def _out_of_credit(failure: str, error: Exception) -> bool:
    """Whether the provider refused the key or has no credit; the error's text is read only for
    the credit message and never kept, as provider errors can quote the request."""
    return (
        failure in ("AuthenticationError", "PermissionDeniedError")
        or "credit balance" in str(error).lower()
    )


def _reason_of(failure: str, out_of_credit: bool) -> Reason:
    """Why a provider call failed, read from its error's type."""
    if failure == "RateLimitError":
        return "rate_limited"
    if "Timeout" in failure:
        return "timed_out"
    return "out_of_credit" if out_of_credit else "failed"


def _reason_of_all(reasons: list[Reason]) -> Reason:
    """Why a whole Fallback List failed: worth retrying if any model's failure was, otherwise
    the reason every model shared, otherwise failed."""
    for temporary in TEMPORARY:
        if temporary in reasons:
            return temporary
    return reasons[0] if reasons and len(set(reasons)) == 1 else "failed"


@dataclass(frozen=True)
class ProviderAnswer:
    text: str
    input_tokens: int
    output_tokens: int


@dataclass(frozen=True)
class Completion:
    text: str
    cost_usd: Decimal
    trace_id: str | None
    model: str


def strip_fences(answer: str) -> str:
    """Models sometimes wrap JSON in a Markdown code fence."""
    return answer.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()


def parse_json(answer: str) -> Any:
    """The JSON value in a model's answer, ignoring a code fence or stray text around it."""
    text = strip_fences(answer)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        starts = [i for i in (text.find("{"), text.find("[")) if i >= 0]
        if not starts:
            raise
        return json.JSONDecoder().raw_decode(text, min(starts))[0]


def answer_list(answer: Any, key: str) -> list[Any]:
    """The list a model's answer holds under `key`, or an empty list when the answer is malformed.
    Its items are unchecked: each caller checks the ones it reads."""
    value = answer.get(key) if isinstance(answer, dict) else None
    return value if isinstance(value, list) else []


@dataclass(frozen=True)
class TraceSettings:
    public_key: str
    secret_key: str
    host: str


# Contact details a posting can hold, removed before it goes to a model that may train.
# ponytail: patterns, not a parser; pay such as "120 000 - 150 000" stays, names aren't caught.
# Currency codes that mark a long number as pay.
CURRENCY_CODES = "USD|EUR|GBP|INR|JPY|CNY|AUD|CAD|CHF|SGD|NZD|SEK|NOK|DKK|IDR|VND|KRW|PHP"
CONTACT_DETAILS = re.compile(
    r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"
    r"|(?:https?://)?(?:[\w-]+\.)?linkedin\.com/in/[^\s,;)]+"
    r"|\+\d[\d\s().-]{6,}\d"
    r"|\(\d{2,4}\)[\s.-]?\d{3,4}[\s.-]?\d{4}"
    r"|\b\d{3}[\s.-]\d{3,4}[\s.-]\d{4}\b"
    # A number dialled within its country, such as 07700 900123 or 020 7946 0958.
    r"|\b0\d{2,4}[\s.-]?\d{3,4}[\s.-]?\d{3,4}\b"
    # Ten or more digits in a row, unless a currency sign or code says it's pay.
    rf"|(?<![$€£₹¥])(?<![$€£₹¥]\s)\b\d{{10,15}}\b(?!\s?(?:{CURRENCY_CODES})\b)",
    re.IGNORECASE,
)


def eligible(model: str, data_class: DataClass) -> bool:
    """Whether this model may ever receive this class of data."""
    rule = _MODELS.get(model)
    return rule is not None and data_class in rule.data_classes


REMOVED = "[removed]"


def strip_contacts(text: str) -> str:
    return CONTACT_DETAILS.sub(REMOVED, text)


OPENROUTER_MAX_OUTPUT_TOKENS = 4000


def provider_options(model: str) -> dict[str, Any]:
    """What LiteLLM needs beyond the model's name for this provider."""
    if model.startswith("cloudflare/"):
        # Workers AI's OpenAI-compatible endpoint.
        # Checked live on 2026-12-04 with live_check.py --free-models.
        account = os.environ["CLOUDFLARE_ACCOUNT_ID"]
        return {
            "model": "openai/" + model.removeprefix("cloudflare/"),
            "api_base": f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/v1",
            "api_key": os.environ["CLOUDFLARE_API_KEY"],
        }
    if model.startswith("openrouter/"):
        # Nemotron reasons at length, so it reasons less, with room; free calls count requests.
        return {"reasoning_effort": "low", "max_tokens": OPENROUTER_MAX_OUTPUT_TOKENS}
    return {}


def load_provider_library() -> None:
    """Import litellm as a process starts. Its import takes seconds, and far longer on a busy
    machine, so the first model call, such as a Form answer someone waits for, doesn't pay it."""
    import litellm  # noqa: F401


def call_provider(
    model: str, messages: list[dict[str, str]], max_tokens: int, step: str
) -> ProviderAnswer:
    """Ask a provider's model. The Model step is for test providers; a real one ignores it."""
    import litellm

    litellm.suppress_debug_info = True
    litellm.telemetry = False
    logging.getLogger("LiteLLM").setLevel(logging.CRITICAL)
    options: dict[str, Any] = {"model": model, "max_tokens": max_tokens}
    options.update(provider_options(model))
    response: Any = litellm.completion(messages=messages, timeout=CALL_TIMEOUT_SECONDS, **options)
    return ProviderAnswer(
        response.choices[0].message.content or "",
        response.usage.prompt_tokens,
        response.usage.completion_tokens,
    )


def trace_settings() -> TraceSettings | None:
    public_key = os.environ.get("LANGFUSE_PUBLIC_KEY")
    secret_key = os.environ.get("LANGFUSE_SECRET_KEY")
    host = os.environ.get("LANGFUSE_HOST")
    if not (public_key and secret_key):
        return None
    if not host:
        log.warning("Tracing is off: set LANGFUSE_HOST to the data region you chose")
        return None
    return TraceSettings(public_key, secret_key, host)


def send_trace(settings: TraceSettings, event: dict[str, Any]) -> None:
    """Send one model call to Langfuse as an OpenTelemetry generation, with metadata only.

    Leaving out prompts and answers is the masking.
    """
    end_ns = time.time_ns()
    start_ns = end_ns - round(float(event["seconds"]) * 1_000_000_000)
    attributes = {
        "langfuse.observation.type": "generation",
        "langfuse.observation.model.name": event["model"],
        "langfuse.observation.usage_details": json.dumps(
            {"input": event["input_tokens"], "output": event["output_tokens"]}
        ),
        "langfuse.observation.cost_details": json.dumps({"total": float(event["cost_usd"])}),
        "langfuse.observation.input": json.dumps(NOT_RECORDED),
        "langfuse.observation.output": json.dumps(NOT_RECORDED),
        "langfuse.trace.name": event["step"],
        "langfuse.user.id": event["user_id"],
    }
    span = {
        "traceId": event["trace_id"],
        "spanId": uuid4().hex[:16],
        "name": event["step"],
        "kind": 1,
        "startTimeUnixNano": str(start_ns),
        "endTimeUnixNano": str(end_ns),
        "attributes": [
            {"key": key, "value": {"stringValue": str(value)}} for key, value in attributes.items()
        ],
    }
    body = {
        "resourceSpans": [
            {
                "resource": {
                    "attributes": [{"key": "service.name", "value": {"stringValue": "job-copilot"}}]
                },
                "scopeSpans": [{"scope": {"name": "job-copilot"}, "spans": [span]}],
            }
        ]
    }
    httpx.post(
        f"{settings.host.rstrip('/')}/api/public/otel/v1/traces",
        json=body,
        auth=(settings.public_key, settings.secret_key),
        # Without this header, Langfuse can take up to 10 minutes to show the data.
        headers={"x-langfuse-ingestion-version": "4"},
        timeout=TRACE_TIMEOUT_SECONDS,
    ).raise_for_status()


def delete_trace(settings: TraceSettings, trace_id: str) -> bool:
    """Delete one trace at Langfuse; whether it's gone. Already gone counts as deleted."""
    response = httpx.delete(
        f"{settings.host.rstrip('/')}/api/public/traces/{trace_id}",
        auth=(settings.public_key, settings.secret_key),
        timeout=TRACE_DELETION_TIMEOUT_SECONDS,
    )
    if response.status_code in (200, 204, 404):
        return True
    log.warning("Trace deletion failed: HTTP %s", response.status_code)
    return False


def _price_of(rule: ModelRule, input_tokens: int, output_tokens: int) -> Decimal:
    return PER_TOKEN * (
        input_tokens * rule.input_usd_per_million + output_tokens * rule.output_usd_per_million
    )


# The start of this calendar month in UTC, when every cap starts again.
MONTH_START = "date_trunc('month', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'"


def spenders(user_id: UUID) -> tuple[UUID, ...]:
    """Whose paid calls count towards a person's cap: the owner's covers evals too."""
    # ponytail: one owner in local mode; evals belong to whoever owns the install.
    return (user_id, EVAL_USER_ID) if user_id == SEEDED_USER_ID else (user_id,)


def caps_for(user_id: UUID) -> tuple[UUID, ...]:
    """Each cap a person's paid call counts against: an eval call is held to the Eval Runs
    cap first, and to the owner's."""
    return (EVAL_USER_ID, SEEDED_USER_ID) if user_id == EVAL_USER_ID else (user_id,)


def cap_and_spent(conn: Any, user_id: UUID) -> tuple[Decimal, Decimal]:
    """A person's monthly cap, and this month's spending towards it."""
    row: Any = conn.execute(
        f"""SELECT u.monthly_cap_usd AS cap,
                   (SELECT COALESCE(SUM(c.cost_usd), 0) FROM model_calls c
                    WHERE c.user_id = ANY(%s) AND c.created_at >= {MONTH_START}) AS spent
            FROM users u WHERE u.id = %s""",
        (list(spenders(user_id)), user_id),
    ).fetchone()
    return Decimal(row["cap"]), Decimal(row["spent"])


def _check_cap(
    user_id: UUID, rule: ModelRule, messages: list[dict[str, str]], max_output_tokens: int
) -> None:
    chars = sum(len(message["content"]) for message in messages)
    estimate = _price_of(rule, _tokens_of(chars), max_output_tokens)
    # ponytail: check then call, so the worker's threads (WORKER_THREADS, 3 by default) can
    # overshoot the cap by up to two calls' estimates each, as a Pack writes its resume and
    # cover letter at once; reserve spend under a lock if that ever matters.
    with connect() as conn:
        for cap_owner in caps_for(user_id):
            cap, spent = cap_and_spent(conn, cap_owner)
            if spent + estimate > cap:
                raise CapReached("The monthly paid API cap has been reached")


def _trace(settings: TraceSettings, event: dict[str, Any]) -> None:
    try:
        send_trace(settings, event)
    except Exception as error:  # Tracing must never lose an answer that was paid for.
        log.warning("Trace not sent: %s", type(error).__name__)


def complete(
    *,
    user_id: UUID,
    model: str,
    data_class: DataClass,
    step: str,
    messages: list[dict[str, str]],
    max_output_tokens: int,
    application_id: UUID | None = None,
) -> Completion:
    if not eligible(model, data_class):
        raise NotEligible(f"{model} may not receive {data_class.value} data")
    rule = _MODELS[model]
    if rule.input_usd_per_million or rule.output_usd_per_million:
        _check_cap(user_id, rule, messages, max_output_tokens)
    if rule.may_train:
        messages = [{**m, "content": strip_contacts(m["content"])} for m in messages]

    started = time.monotonic()
    failure = ""
    out_of_credit = False
    try:
        answer = call_provider(model, messages, max_output_tokens, model_step(step))
    except Exception as error:
        failure = type(error).__name__
        out_of_credit = _out_of_credit(failure, error)
    if failure:
        # Provider errors can quote the request, so only the error's type goes any further.
        # Raising out here keeps the original error off this exception's context too.
        log.warning("Model call failed: step=%s model=%s %s", step, model, failure)
        raise ModelUnavailable(
            f"{model} failed: {failure}", _reason_of(failure, out_of_credit), out_of_credit
        )

    cost = _price_of(rule, answer.input_tokens, answer.output_tokens)
    settings = trace_settings()
    # A failed send may still have been delivered, so the ID is kept for later deletion.
    trace_id = uuid4().hex if settings else None
    with connect() as conn:
        conn.execute(
            # Linked to its Application only if that still exists: a slow call can end after
            # it's deleted, and its spending must still count.
            """INSERT INTO model_calls (user_id, model, step, input_tokens, output_tokens,
                                        cost_usd, trace_id, application_id)
               VALUES (%s, %s, %s, %s, %s, %s, %s,
                       (SELECT a.id FROM applications a WHERE a.id = %s AND a.user_id = %s))""",
            (
                user_id,
                model,
                step,
                answer.input_tokens,
                answer.output_tokens,
                cost,
                trace_id,
                application_id,
                user_id,
            ),
        )
    if settings:
        _trace(
            settings,
            {
                "trace_id": trace_id,
                "user_id": str(user_id),
                "step": step,
                "model": model,
                "input_tokens": answer.input_tokens,
                "output_tokens": answer.output_tokens,
                "cost_usd": str(cost),
                "seconds": round(time.monotonic() - started, 3),
            },
        )
    if not answer.text.strip():
        # A reasoning model can spend every token before answering; the next model is tried.
        log.warning("Model call failed: step=%s model=%s EmptyAnswer", step, model)
        raise ModelUnavailable(f"{model} failed: EmptyAnswer", "empty_answer")
    log.info("Model call done: step=%s model=%s trace=%s", step, model, trace_id)
    return Completion(answer.text, cost, trace_id, model)


FREE_IN_USE = "free models that don't train on your data are in use"
NO_KEY = (
    f"No Anthropic key is set, so {FREE_IN_USE}. To use Claude Haiku, add ANTHROPIC_API_KEY "
    "to your .env file and restart the app."
)
NO_CREDIT = (
    f"Anthropic didn't accept your key or your account is out of credit, so {FREE_IN_USE} "
    "until tomorrow. Add credit or check your key in the Anthropic Console."
)
AT_CAP = (
    f"You've reached this month's cap, so {FREE_IN_USE} until the 1st. Raise the cap above "
    "to use Claude Haiku again."
)


@dataclass(frozen=True)
class ModelStatus:
    paid: bool
    # Why free models are in use, and what to do about it, when they are.
    note: str | None
    groq_zdr_confirmed: bool
    # Free models are in use and none may receive personal data yet.
    personal_work_waits: bool


def model_name(model: str) -> str:
    return MODEL_NAMES.get(model, model)


def settings_owner(user_id: UUID) -> UUID:
    """Whose keys and model settings a call uses: evals use the owner's."""
    return SEEDED_USER_ID if user_id == EVAL_USER_ID else user_id


def has_keys(model: str) -> bool:
    provider = model.split("/", 1)[0]
    return all(os.environ.get(name) for name in PROVIDER_KEYS[provider])


def data_policy(model: str) -> tuple[str, str]:
    """The name of the provider that runs this model, and the link to its data policy."""
    return DATA_POLICIES[model.split("/", 1)[0]]


def is_free(model: str) -> bool:
    """Whether the model costs nothing at its rates, so it never counts against the cap."""
    rule = _MODELS[model]
    return not (rule.input_usd_per_million or rule.output_usd_per_million)


def approved_model(user_id: UUID, step: str) -> str | None:
    """The model the owner approved for this model step, if any."""
    with connect() as conn:
        row: Any = conn.execute(
            "SELECT model FROM step_models WHERE user_id = %s AND step = %s",
            (settings_owner(user_id), step),
        ).fetchone()
    return row["model"] if row else None


def _ordered(user_id: UUID, step: str, models: Sequence[str]) -> Sequence[str]:
    """The Fallback List for this call: a Challenger alone, or the approved model first."""
    challenger = _challenger.get()
    if challenger and challenger.step == step:
        return (challenger.model,)
    approved = approved_model(user_id, step)
    return (approved, *(m for m in models if m != approved)) if approved else models


def model_settings(user_id: UUID) -> Any:
    """Whether Groq's Zero Data Retention is confirmed, and until when paid models are out."""
    with connect() as conn:
        return conn.execute(
            """SELECT groq_zdr_confirmed, paid_unavailable_until, paid_unavailable_reason
               FROM users WHERE id = %s""",
            (settings_owner(user_id),),
        ).fetchone()


def _skip(model: str, data_class: DataClass, settings: Any) -> bool:
    if not has_keys(model):
        return True
    if model.startswith("groq/") and data_class is DataClass.PERSONAL:
        return not settings["groq_zdr_confirmed"]
    until = settings["paid_unavailable_until"]
    return not is_free(model) and until is not None and until > datetime.now(UTC)


def _usable_models(user_id: UUID, step: str) -> tuple[list[str], Decimal]:
    """The models a call could use now, in complete_first's order, and what's left under this
    month's cap for paid ones."""
    record = step_for(step)
    models, data_class = record.models, record.data_class
    settings = model_settings(user_id)
    with connect() as conn:
        cap, spent = cap_and_spent(conn, settings_owner(user_id))
    ordered = _ordered(user_id, model_step(step), models)
    return [m for m in ordered if not _skip(m, data_class, settings)], cap - spent


def model_status(user_id: UUID) -> ModelStatus:
    """Which models personal-data work uses now, by the same rules complete_first follows."""
    settings = model_settings(user_id)
    with connect() as conn:
        cap, spent = cap_and_spent(conn, settings_owner(user_id))
    if not has_keys(HAIKU):
        note: str | None = NO_KEY
    elif _skip(HAIKU, DataClass.PERSONAL, settings):
        note = settings["paid_unavailable_reason"]
    elif spent >= cap:
        note = AT_CAP
    else:
        note = None
    free_ready = any(
        not _skip(model, DataClass.PERSONAL, settings)
        for model in PERSONAL_MODELS
        if is_free(model)
    )
    return ModelStatus(
        paid=note is None,
        note=note,
        groq_zdr_confirmed=settings["groq_zdr_confirmed"],
        personal_work_waits=note is not None and not free_ready,
    )


def _failed(user_id: UUID, step: str) -> None:
    """Count a whole Fallback List failing, and pause the step at the third in a row."""
    with connect() as conn:
        conn.execute(
            f"""INSERT INTO step_pauses AS s (user_id, step, failures)
                VALUES (%(user)s, %(step)s, 1)
                ON CONFLICT (user_id, step) DO UPDATE SET
                    failures = CASE WHEN s.failures + 1 >= {PAUSE_AFTER_FAILURES} THEN 0
                                    ELSE s.failures + 1 END,
                    paused_until = CASE WHEN s.failures + 1 >= {PAUSE_AFTER_FAILURES}
                                        THEN now() + interval '{PAUSE_MINUTES} minutes'
                                        ELSE s.paused_until END""",
            {"user": user_id, "step": step},
        )


def resume_steps(conn: Any, user_id: UUID, steps: Sequence[str]) -> None:
    """Start these model steps again now, as Retry does, with their failure count cleared, in
    the caller's transaction."""
    conn.execute(
        "DELETE FROM step_pauses WHERE user_id = %s AND step = ANY(%s)", (user_id, list(steps))
    )


def paused_steps(user_id: UUID) -> list[tuple[str, datetime]]:
    """Each model step paused now, and until when."""
    with connect() as conn:
        rows = conn.execute(
            """SELECT step, paused_until FROM step_pauses
               WHERE user_id = %s AND paused_until > now() ORDER BY step""",
            (user_id,),
        ).fetchall()
    return [(row["step"], row["paused_until"]) for row in rows]


def _succeeded(user_id: UUID, step: str) -> None:
    """Clear a step's failure count, but not a pause another worker thread set meanwhile."""
    with connect() as conn:
        conn.execute(
            """DELETE FROM step_pauses WHERE user_id = %s AND step = %s
               AND (paused_until IS NULL OR paused_until <= now())""",
            (user_id, step),
        )


@dataclass(frozen=True)
class Estimate:
    # The model that would take the calls now, or None when none can.
    model: str | None
    cost_usd: Decimal
    # Whether these calls cost nothing; with none to price, even a paid model's do.
    free: bool


def estimate(user_id: UUID, step: str, calls: Sequence[tuple[int, int]]) -> Estimate:
    """What these planned calls on a step would cost now, each given as its request's characters
    and its answer's expected tokens, priced at the model that would take them: the Challenger
    or Approved model first, as a real call, with a paid one only if every call fits the cap."""
    usable, room = _usable_models(user_id, step)
    for model in usable:
        rule = _MODELS[model]
        cost = sum(
            (_price_of(rule, _tokens_of(chars), out) for chars, out in calls),
            Decimal(0),
        )
        if not is_free(model) and cost > room:
            continue
        return Estimate(model, cost, not cost)
    return Estimate(None, Decimal(0), False)


def price(model: str, input_tokens: int, output_tokens: int) -> Decimal:
    """What these tokens cost at this model's rates."""
    return _price_of(_MODELS[model], input_tokens, output_tokens)


def challenger_can_run(user_id: UUID, challenger: Challenger) -> bool:
    """Whether a Challenger can be tried for the person now: its model isn't already approved for
    its step, and may take the step's data, such as Groq once Zero Data Retention is confirmed."""
    step, model = challenger
    if approved_model(user_id, step) == model:
        return False
    data_class = STEPS[step].data_class
    return eligible(model, data_class) and not _skip(model, data_class, model_settings(user_id))


def _paid_out_until_tomorrow(user_id: UUID) -> None:
    tomorrow = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(
        days=1
    )
    with connect() as conn:
        conn.execute(
            """UPDATE users SET paid_unavailable_until = %s, paid_unavailable_reason = %s
               WHERE id = %s""",
            (tomorrow, NO_CREDIT, settings_owner(user_id)),
        )


def complete_first(
    *,
    user_id: UUID,
    step: str,
    messages: list[dict[str, str]],
    max_output_tokens: int,
    application_id: UUID | None = None,
    models: Sequence[str] | None = None,
    data_class: DataClass | None = None,
) -> Completion:
    """Call the first model on a Fallback List that can take the call: the step's own list
    and data class, unless a test or the live check names others.

    A model is passed over without its keys, for Groq with personal data until Zero Data
    Retention is confirmed, and for a paid model at the cap or when its credit ran out today.
    Eval Cases stop at the Eval Runs cap instead, so they never test a model the person isn't using.
    """
    on_step = model_step(step)
    record = STEPS.get(on_step)
    if record:
        # A test or the live check may name its own list, but never a weaker data class.
        if data_class is DataClass.POSTING and record.data_class is DataClass.PERSONAL:
            raise NotEligible(f"{step} takes personal data, so it can't be called as posting")
        models = record.models if models is None else models
        data_class = record.data_class if data_class is None else data_class
    if models is None or data_class is None:
        raise ValueError(f"{step} has no model step, so its models and data class must be named")
    until = dict(paused_steps(user_id)).get(on_step)
    if until:
        raise StepPaused(f"{step_label(on_step)} is paused until {until:%H:%M} UTC")
    models = _ordered(user_id, on_step, models)
    for model in models:
        if not eligible(model, data_class):
            raise NotEligible(f"{model} may not receive {data_class.value} data")
    settings = model_settings(user_id)
    failures: list[str] = []
    reasons: list[Reason] = []
    # Only models that were called and failed count towards a pause, not the cap or missing keys.
    called_and_failed = False
    for model in models:
        if _skip(model, data_class, settings):
            continue
        for attempt in range(1, RATE_LIMIT_TRIES + 1):
            try:
                completion = complete(
                    user_id=user_id,
                    model=model,
                    data_class=data_class,
                    step=step,
                    messages=messages,
                    max_output_tokens=max_output_tokens,
                    application_id=application_id,
                )
                used = _used.get()
                if used is not None:
                    used[on_step] = completion.model
                _succeeded(user_id, on_step)
                return completion
            except CapReached:
                if user_id == EVAL_USER_ID:
                    raise
                failures.append(f"{model}: monthly cap reached")
                reasons.append("cap")
            except ModelUnavailable as error:
                if error.rate_limited and attempt < RATE_LIMIT_TRIES:
                    # ponytail: waits in this worker thread, holding it; the other threads go
                    # on, but share the limit. Rate-limit per provider if many people use it.
                    time.sleep(RATE_LIMIT_WAIT_SECONDS)
                    continue
                if error.out_of_credit and not is_free(model):
                    _paid_out_until_tomorrow(user_id)
                reasons.append(error.reason)
                called_and_failed = True
                failures.append(str(error))
            break
    if called_and_failed:
        _failed(user_id, on_step)
    raise ModelUnavailable(
        "; ".join(failures) or "No model is set up for this step", _reason_of_all(reasons)
    )


def ask_json(
    user_id: UUID,
    step: str,
    system: str,
    message: dict[str, Any] | str,
    max_output_tokens: int,
    *,
    application_id: UUID | None = None,
    parse: Callable[[str], Any] = parse_json,
) -> tuple[Any, str]:
    """Send a system prompt and a message, a dict as JSON or a text as it is, on the step's
    Fallback List, and return the parsed answer and the model that gave it."""
    completion = complete_first(
        user_id=user_id,
        step=step,
        messages=[
            {"role": "system", "content": system},
            {
                "role": "user",
                "content": message if isinstance(message, str) else json.dumps(message),
            },
        ],
        max_output_tokens=max_output_tokens,
        application_id=application_id,
    )
    return parse(completion.text), completion.model

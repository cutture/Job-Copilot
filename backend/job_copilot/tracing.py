"""Tracing: each model call's metadata sent to Langfuse, and deleted from it. Prompts and
answers are never sent."""

import json
import logging
import os
import time
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import httpx

log = logging.getLogger(__name__)

TRACE_TIMEOUT_SECONDS = 5
# A deletion isn't on any model call's path, so it may wait longer.
TRACE_DELETION_TIMEOUT_SECONDS = 10
NOT_RECORDED = "Not recorded: Job Copilot never sends prompt or answer text"


@dataclass(frozen=True)
class TraceSettings:
    public_key: str
    secret_key: str
    host: str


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


def send_safely(settings: TraceSettings, event: dict[str, Any]) -> None:
    """Send a trace, logging only its error's type if that fails."""
    try:
        send_trace(settings, event)
    except Exception as error:  # Tracing must never lose an answer that was paid for.
        log.warning("Trace not sent: %s", type(error).__name__)

"""Live check of the running app against the real models, with an invented Job Posting.

    python scripts/live_check.py              # the app at http://127.0.0.1:8765, or WEB_PORT
    python scripts/live_check.py --self-test  # checks this script's own file reading
    python scripts/live_check.py --free-filter-models  # Filter's train-allowed free models

It pastes an invented posting, waits for Filter and rating, clicks Apply, waits for the
Application Pack, ticks the review and downloads both files. It prints only counts, Bands and
statuses, never Evidence or document text, then deletes its own posting through the API, which
takes the Match, Application and Pack with it. Nothing is ever marked Submitted.

--free-filter-models asks each free Filter model whose key is set, inside the worker, to read
the invented posting's facts. It prints each model's ID, whether it answered with usable facts
and its work arrangement, and any rate-limit headers, and nothing else the model wrote.
"""

import html
import io
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
import zipfile
from collections import Counter
from typing import Any

# Follows WEB_PORT, and docker compose follows COMPOSE_PROJECT_NAME, so a branch project works too.
API = f"http://127.0.0.1:{os.environ.get('WEB_PORT', '8765')}"
MARKER = "(invented test posting)"
POSTING = f"""Senior Applied AI Engineer {MARKER}
Example Labs, fully remote, from anywhere in the world. Employment, full time.
You will build LLM features with Python, design retrieval pipelines and evaluate model output.
You need 3+ years of Python, experience building LLM or retrieval systems, and experience
evaluating model output. FastAPI and Postgres are a plus. Apply at careers@example.com.
"""
# Words for the app's own screens, which must never reach a downloaded file.
APP_LABELS = ["Evidence", "Removed", "Self-reported", "self_reported", "Claim", "Verification"]
WAIT_SECONDS = 600


def call(method: str, path: str, body: Any = None) -> Any:
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(
        API + path, data=data, method=method, headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        content = response.read()
    return json.loads(content) if content else None


def get_bytes(path: str) -> bytes:
    with urllib.request.urlopen(API + path, timeout=30) as response:
        return bytes(response.read())


def docx_text(content: bytes) -> str:
    """The text of a DOCX file's body, as a reader sees it."""
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        xml = archive.read("word/document.xml").decode()
    return html.unescape(re.sub(r"<[^>]+>", " ", xml))


# The worker's two notes on lines Verification skipped, which hold counts and kinds only.
SKIPPED = re.compile(r"Verification left (\d+) lines? unjudged: (\{.*\})")
STILL = re.compile(r"Lines still unjudged after asking again: (\{.*\})")


def unjudged_lines(since: float) -> str:
    """How many lines Verification skipped since then, by kind, and how many it still skipped
    when asked again."""
    read = subprocess.run(
        ["docker", "compose", "logs", "worker", "--since", f"{int(time.time() - since) + 1}s"],
        capture_output=True,
        text=True,
        check=False,
    )
    if read.returncode != 0:
        return "couldn't read the worker log"
    skipped = [m.groups() for m in map(SKIPPED.search, read.stdout.splitlines()) if m]
    still = [m.group(1) for m in map(STILL.search, read.stdout.splitlines()) if m]
    if not skipped:
        return "none"
    first = ", ".join(f"{count} {kinds}" for count, kinds in skipped)
    return f"{first}; still unjudged after asking again: {', '.join(still) or 'none'}"


def wait(check: Any) -> Any:
    deadline = time.time() + WAIT_SECONDS
    while time.time() < deadline:
        value = check()
        if value is not None:
            return value
        time.sleep(3)
    raise TimeoutError("The app didn't finish in time")


def posting(posting_id: str) -> dict[str, Any]:
    postings = call("GET", "/api/job-postings")
    found: dict[str, Any] = next(p for p in postings if p["id"] == posting_id)
    return found


def check(posting_id: str) -> None:
    def rated_or_set_aside() -> dict[str, Any] | None:
        found = posting(posting_id)
        set_aside = found["status"] in ("filtered", "model_unavailable", "not_rated")
        done = found.get("match") or set_aside
        return found if done else None

    rated = wait(rated_or_set_aside)
    print("posting:", rated["status"], "band:", (rated.get("match") or {}).get("band"))
    if not rated.get("match"):
        return
    application = call("POST", "/api/applications", {"job_posting_id": posting_id})
    base = f"/api/applications/{application['id']}"
    started = time.time()

    def written() -> dict[str, Any] | None:
        found: dict[str, Any] = call("GET", base)
        return found if found["pack"]["status"] != "generating" else None

    view = wait(written)
    pack = view["pack"]
    print(f"pack: {pack['status']} in {time.time() - started:.0f}s, model: {pack['model']}")
    print("lines Verification skipped:", unjudged_lines(started) or "none")
    if pack["status"] != "ready":
        print("warning:", pack["warning"])
        return
    print(
        "resume claims by section:",
        {
            s["kind"]: len(s["claims"])
            + sum(1 + len(g["claims"]) for g in s.get("groups", []))
            + sum(1 + len(r["lines"]) for r in s["roles"])
            for s in pack["resume"]["sections"]
        },
    )
    print("cover letter sentences:", [len(p) for p in pack["cover_letter"]["paragraphs"]])
    removed = [r["text"] for r in pack["removed_claims"]]
    print("removed claims:", dict(Counter(r["kind"] for r in pack["removed_claims"])))
    coverage = pack["coverage"] or {"score": None, "counted": []}
    in_resume = sum(bool(r["in_resume"]) for r in coverage["counted"])
    counted = len(coverage["counted"])
    print(f"keyword coverage: {coverage['score']}%, {in_resume} of {counted} in the resume")
    call("PUT", f"{base}/review", {"reviewed": True})
    # Both pairs; each download has already passed the app's own ATS check.
    for pair in ("styled", "plain"):
        for name in ("resume.docx", "cover-letter.docx"):
            text = docx_text(get_bytes(f"{base}/{name}?pair={pair}"))
            leaked = sum(claim in text for claim in removed + APP_LABELS)
            print(f"{pair} {name}: {len(text.split())} words, removed or labels found: {leaked}")
    # Read in memory and counted only; it holds the person's own data, so nothing is printed.
    with zipfile.ZipFile(io.BytesIO(get_bytes("/api/export"))) as export:
        names = export.namelist()
    folders = {n.split("/")[1] for n in names if n.startswith("applications/")}
    print(f"export: {len(names)} files, {len(folders)} Applications")
    print("cost:", call("GET", base)["cost_usd"])


def main() -> None:
    created = call("POST", "/api/job-postings", {"text": POSTING})
    try:
        check(created["id"])
    finally:
        # Only the posting this run made, and only while it still carries the marker.
        if MARKER in posting(created["id"])["text"]:
            urllib.request.urlopen(
                urllib.request.Request(API + f"/api/job-postings/{created['id']}", method="DELETE"),
                timeout=30,
            )
            print("cleaned up: the invented posting, its Match, Application and Pack")


# Runs inside the worker, with the app's own gateway and keys.
FREE_FILTER_CHECK = """
import json, sys
from unittest import mock
from job_copilot import filter, gateway
from job_copilot.db import EVAL_USER_ID
import litellm
seen = {}
real = litellm.completion
def completion(**kwargs):
    response = real(**kwargs)
    headers = getattr(response, "_hidden_params", {}).get("additional_headers") or {}
    seen["limits"] = {k: v for k, v in headers.items() if "ratelimit" in k.lower()}
    return response
posting = sys.stdin.read()
for model in (gateway.GEMINI_POSTING, gateway.OPENROUTER_POSTING, gateway.MISTRAL_POSTING):
    if not gateway.has_keys(model):
        print(model, "skipped: no key")
        continue
    seen.clear()
    try:
        with mock.patch.object(litellm, "completion", completion):
            done = gateway.complete(user_id=EVAL_USER_ID, model=model,
                data_class=gateway.DataClass.POSTING, step="filter",
                messages=[{"role": "system", "content": filter.FACTS_PROMPT},
                          {"role": "user", "content": posting}],
                max_output_tokens=filter.FILTER_MAX_OUTPUT_TOKENS)
        facts = filter.PostingFacts.model_validate(gateway.parse_json(done.text))
        print(model, "ok:", facts.work_arrangement, "limits:", json.dumps(seen.get("limits")))
    except Exception as error:
        print(model, "failed:", type(error).__name__)
"""


def free_filter_models() -> None:
    subprocess.run(
        ["docker", "compose", "exec", "-T", "worker", "python", "-c", FREE_FILTER_CHECK],
        input=POSTING,
        text=True,
        check=True,
    )


def self_test() -> None:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("word/document.xml", "<w:p><w:t>R&amp;D &lt;lead&gt;</w:t></w:p>")
    assert "R&D <lead>" in docx_text(out.getvalue())
    print("live_check self-test passed")


if __name__ == "__main__":
    if sys.argv[1:] == ["--self-test"]:
        self_test()
    elif sys.argv[1:] == ["--free-filter-models"]:
        free_filter_models()
    else:
        main()

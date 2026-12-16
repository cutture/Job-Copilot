"""Live check of the running app against the real models, with an invented Job Posting.

    python scripts/live_check.py              # the app at http://127.0.0.1:8765, or WEB_PORT
    python scripts/live_check.py --self-test  # checks this script's own file and argument reading
    python scripts/live_check.py --free-models  # each free model whose key is set

It pastes an invented posting, waits for Filter and rating, clicks Apply, waits for the
Application Pack, ticks the review and downloads both files. It prints only counts, Bands and
statuses, never Evidence, document text, a model's name or a warning's text, then deletes its
own posting through the API, which takes the Match, Application and Pack with it. Nothing is
ever marked Submitted.

--free-models asks each free model on a Fallback List whose key is set, inside the worker, to
read the invented posting's facts. It prints each model's ID, whether it answered with usable facts,
and nothing the model wrote. LiteLLM passes on no rate-limit
headers, so free limits are read in each provider's console.
"""

import argparse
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
from contextlib import redirect_stderr, redirect_stdout
from typing import Any
from unittest import mock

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
    print(f"pack: {pack['status']} in {time.time() - started:.0f}s")
    print("lines Verification skipped:", unjudged_lines(started) or "none")
    if pack["status"] != "ready":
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
    # Form answers call a model from the API, not the worker, and must be traced as well.
    asked = time.time()
    call("POST", f"{base}/form-answers/questions", {"question": "Why do you want this role?"})
    print("API model call traced:", traced_calls(application["id"], "form_answers") == 1)
    api_log = subprocess.run(
        ["docker", "compose", "logs", "api", "--since", f"{int(time.time() - asked) + 1}s"],
        capture_output=True,
        text=True,
        check=False,
    )
    sent = api_log.stdout.count("Trace not sent") if api_log.returncode == 0 else "unknown"
    print("API traces not sent:", sent)
    print("cost:", call("GET", base)["cost_usd"])


def traced_calls(application_id: str, step: str) -> int:
    """How many of this Application's calls of this step stored a trace ID: a count only."""
    count = subprocess.run(
        [
            "docker",
            "compose",
            "exec",
            "-T",
            "db",
            "psql",
            "-U",
            "job_copilot",
            "-d",
            "job_copilot",
            "-tA",
            "-v",
            f"app={application_id}",
            "-v",
            f"step={step}",
        ],
        input="SELECT count(*) FROM model_calls WHERE application_id = :'app' "
        "AND step = :'step' AND trace_id IS NOT NULL;",
        capture_output=True,
        text=True,
        check=True,
    )
    return int(count.stdout.strip())


# A new app's Profile is empty, and a Pack is written only from Confirmed Evidence.
INVENTED_EVIDENCE = [
    "Senior Software Engineer, Example Co, Jan 2021 to Dec 2025",
    "Built LLM features in Python for Example Co",
    "Designed retrieval pipelines with Postgres and FastAPI at Example Co",
    "Evaluated model output with automated test sets at Example Co",
    "Python, FastAPI, Postgres, retrieval, LLM evaluation",
]


def add_invented_evidence(added: list[int]) -> bool:
    """On a new app only, add invented Evidence, recording each ID as it's added.

    Never on an app with data: new Evidence marks existing Matches as Profile changed.
    """
    evidence = call("GET", "/api/profile")["evidence"]
    if any(item["confirmed"] for item in evidence):
        return True
    if evidence or call("GET", "/api/job-postings"):
        print("stopped: this app's Profile has no Confirmed Evidence; confirm some first")
        return False
    for text in INVENTED_EVIDENCE:
        added.append(call("POST", "/api/evidence", {"text": text})["id"])
    print(f"added {len(added)} invented Evidence items: this is a new app")
    return True


def main() -> None:
    added: list[int] = []
    try:
        if not add_invented_evidence(added):
            sys.exit(1)
        created = call("POST", "/api/job-postings", {"text": POSTING})
        try:
            check(created["id"])
        finally:
            # Only the posting this run made, by the ID it was given, as with the Evidence.
            call("DELETE", f"/api/job-postings/{created['id']}")
            print("cleaned up: the invented posting, its Match, Application and Pack")
    finally:
        # Only the Evidence this run added, by the IDs it was given; one failure skips none.
        failed = 0
        for evidence_id in added:
            try:
                call("DELETE", f"/api/evidence/{evidence_id}")
            except OSError:
                failed += 1
        if added:
            print(f"cleaned up: {len(added) - failed} of {len(added)} invented Evidence items")


# Runs inside the worker, with the app's own gateway and keys. It asks each free model in turn,
# so it calls gateway.complete rather than ask_json, which always takes the Fallback List.
FREE_MODELS_CHECK = """
import sys
from job_copilot import filter, gateway, model_rules
from job_copilot.db import EVAL_USER_ID
posting = sys.stdin.read()
free = [m for m in dict.fromkeys(model_rules.POSTING_MODELS + model_rules.PERSONAL_MODELS)
        if model_rules.is_free(m)]
for model in free:
    if not gateway.has_keys(model):
        print(model, "skipped: no key")
        continue
    try:
        done = gateway.complete(user_id=EVAL_USER_ID, model=model,
                data_class=model_rules.DataClass.POSTING, step="live_check",
                messages=[{"role": "system", "content": filter.FACTS_PROMPT},
                          {"role": "user", "content": posting}],
                max_output_tokens=filter.FILTER_MAX_OUTPUT_TOKENS)
        filter.PostingFacts.model_validate(gateway.parse_json(done.text))
        print(model, "ok")
    except Exception as error:
        print(model, "failed:", type(error).__name__)
"""


STATUS_LINE = re.compile(r"\S+ (ok|skipped: no key|failed: \w+)")


def status_lines(output: str) -> tuple[list[str], int]:
    """The check's own status lines, and how many other lines (a library's logs) were held back."""
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    kept = [line for line in lines if STATUS_LINE.fullmatch(line)]
    return kept, len(lines) - len(kept)


def free_models() -> None:
    # Captured, so a library's log line or warning inside the worker never reaches the terminal.
    done = subprocess.run(
        ["docker", "compose", "exec", "-T", "worker", "python", "-c", FREE_MODELS_CHECK],
        input=POSTING,
        text=True,
        capture_output=True,
        check=False,
    )
    kept, held = status_lines(done.stdout + "\n" + done.stderr)
    for line in kept:
        print(line)
    print(f"other worker lines held back: {held}")
    if done.returncode != 0:
        sys.exit(f"the free-models check stopped with code {done.returncode}")


def self_test() -> None:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("word/document.xml", "<w:p><w:t>R&amp;D &lt;lead&gt;</w:t></w:p>")
    assert "R&D <lead>" in docx_text(out.getvalue())
    # Only the free-models check's own status lines are passed on from the worker.
    worker_said = (
        "groq/llama-3.3-70b ok\n"
        "LiteLLM: Retrying after a rate limit\n"
        "cerebras/qwen-3 skipped: no key\n"
        "gemini/gemini-2.5-flash failed: RateLimitError\n"
        "gemini/gemini-2.5-flash failed: the model said something\n"
    )
    assert status_lines(worker_said) == (
        [
            "groq/llama-3.3-70b ok",
            "cerebras/qwen-3 skipped: no key",
            "gemini/gemini-2.5-flash failed: RateLimitError",
        ],
        2,
    )
    # --help, or any argument it doesn't know, stops with the usage before calling anything.
    fails_if_called = mock.Mock(side_effect=AssertionError("called the app"))
    for argv, code in ((["--help"], 0), (["--nope"], 2), (["8766"], 2)):
        said = io.StringIO()
        with (
            mock.patch("urllib.request.urlopen", fails_if_called),
            mock.patch("subprocess.run", fails_if_called),
            redirect_stdout(said),
            redirect_stderr(said),
        ):
            try:
                run(argv)
            except SystemExit as stopped:
                assert stopped.code == code, (argv, stopped.code)
            else:
                raise AssertionError(f"{argv} didn't stop")
        assert "usage:" in said.getvalue(), argv
    print("live_check self-test passed")


def run(argv: list[str]) -> None:
    # Read first, so a mistyped argument stops here rather than running the check on the app.
    parser = argparse.ArgumentParser(
        description="Live check of the running app against the real models."
    )
    which = parser.add_mutually_exclusive_group()
    which.add_argument(
        "--self-test", action="store_true", help="check this script's own file and argument reading"
    )
    which.add_argument(
        "--free-models", action="store_true", help="each free model whose key is set"
    )
    args = parser.parse_args(argv)
    if args.self_test:
        self_test()
    elif args.free_models:
        free_models()
    else:
        main()


if __name__ == "__main__":
    run(sys.argv[1:])

# ruff: noqa: E501 -- the page scripts below are JavaScript, kept on one line each.
"""Real-browser test of the extension on live Greenhouse forms. Never submits.

Loads extension/ into Chromium, opens a public job form on each board given, and fills it
through the extension's own content script with invented example.com data. It reports whether
the values stay through the page's own re-rendering, whether an embedded form is reached, whether
a script can attach a file, and any sign of a bot check. Nothing is clicked or submitted, and
the browser profile is thrown away afterwards.

Usage: extension_browser_test.py [board ...]   Needs: pip install playwright && playwright install chromium
"""

import http.server
import json
import sys
import tempfile
import threading
import urllib.request
from pathlib import Path
from typing import Any

from playwright.sync_api import BrowserContext, Page, Worker, sync_playwright

EXTENSION = Path(__file__).resolve().parent.parent / "extension"
API = "https://boards-api.greenhouse.io/v1/boards"
CONTACT = [
    {"name": "first_name", "label": "First Name", "value": "Ada"},
    {"name": "last_name", "label": "Last Name", "value": "Example"},
    {"name": "email", "label": "Email", "value": "ada@example.com"},
    {"name": "phone", "label": "Phone", "value": "+1 555 0100"},
]
WRITTEN = "I build retrieval systems and evaluate them with my team."
# The smallest PDF, for the file-attach probe; invented content.
PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


def get(url: str) -> Any:
    with urllib.request.urlopen(url, timeout=30) as response:
        return json.load(response)


def first_job(board: str) -> tuple[str, list[dict[str, Any]]]:
    """The board's first job, or the one given as board:job."""
    board, _, job_id = board.partition(":")
    job_id = job_id or str(get(f"{API}/{board}/jobs")["jobs"][0]["id"])
    form = get(f"{API}/{board}/jobs/{job_id}?questions=true")
    return job_id, form.get("questions") or []


def plan_for(questions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Contact fields, plus the first free-text question as a written answer."""
    for question in questions:
        types = {f.get("type") for f in question.get("fields") or []}
        if types == {"textarea"}:
            return [*CONTACT, {"label": question["label"], "value": WRITTEN}]
    return list(CONTACT)


def worker(context: BrowserContext) -> Worker:
    return (
        context.service_workers[0]
        if context.service_workers
        else context.wait_for_event("serviceworker")
    )


def last_tab(sw: Worker) -> int:
    return int(
        sw.evaluate("async () => Math.max(...(await chrome.tabs.query({})).map((t) => t.id))")
    )


def form_frame(page: Page) -> Any:
    return next(
        (f for f in page.frames if "greenhouse.io" in f.url and f.query_selector("form")),
        page.main_frame,
    )


def values(page: Page, plan: list[dict[str, Any]]) -> dict[str, str]:
    frame = form_frame(page)
    return {
        entry["label"][:40]: frame.evaluate(
            """(entry) => {
                const norm = (t) => (t || "").replace(/\\*/g, " ").replace(/\\s+/g, " ").trim().toLowerCase();
                const fields = [...document.querySelectorAll("input, textarea")];
                const field = entry.name
                  ? fields.find((f) => f.name === entry.name || f.id === entry.name)
                  : fields.find((f) => f.labels?.[0] && norm(f.labels[0].textContent) === norm(entry.label));
                return field ? field.value : "(no field)";
            }""",
            entry,
        )
        for entry in plan
    }


def bot_signs(page: Page) -> dict[str, Any]:
    return {
        "recaptcha_frames": sum("recaptcha" in f.url for f in page.frames),
        "challenge_visible": page.evaluate(
            """() => [...document.querySelectorAll("iframe")].some((f) =>
                /challenge/i.test(f.title || "") && f.getBoundingClientRect().height > 50)"""
        ),
    }


def attach_probe(page: Page) -> str:
    """Whether a script can attach a file: sets the resume input from the page, then reads it back."""
    frame = form_frame(page)
    return str(
        frame.evaluate(
            """(bytes) => {
                const input = document.querySelector("input[type=file]");
                if (!input) return "no file input";
                const transfer = new DataTransfer();
                transfer.items.add(new File([new Uint8Array(bytes)], "resume-example.pdf", { type: "application/pdf" }));
                input.files = transfer.files;
                input.dispatchEvent(new Event("change", { bubbles: true }));
                return new Promise((done) => setTimeout(() => done(
                  `files=${input.files.length}; shown=${document.body.innerText.includes("resume-example.pdf")}`
                ), 1500));
            }""",
            list(PDF),
        )
    )


def fill_and_check(page: Page, sw: Worker, plan: list[dict[str, Any]]) -> dict[str, Any]:
    # A person clicks Fill well after the page has loaded and its scripts have started.
    page.wait_for_timeout(3000)
    tab = last_tab(sw)
    job = sw.evaluate("(tab) => chrome.tabs.sendMessage(tab, { type: 'job' })", tab)
    report = sw.evaluate(
        "([tab, jobId, plan]) => chrome.tabs.sendMessage(tab, { type: 'fill', jobId, plan })",
        [tab, (job or {}).get("jobId"), plan],
    )
    filled_now = values(page, plan)
    # The person's own typing in another empty field makes the page re-render; the filled
    # values must stay.
    frame = form_frame(page)
    other = frame.evaluate(
        """() => {
            const f = [...document.querySelectorAll("input[type=text]")].find((f) => !f.value && f.offsetParent);
            if (f) f.setAttribute("data-test-other", "1");
            return Boolean(f);
        }"""
    )
    if other:
        frame.type("[data-test-other]", "x")
        frame.press("[data-test-other]", "Tab")
    page.wait_for_timeout(1500)
    return {
        "job_reply": job,
        "report": report,
        "after_fill": filled_now,
        "after_rerender": values(page, plan),
        "bot": bot_signs(page),
    }


def serve_embed(board: str, job_id: str) -> str:
    html = (
        "<!doctype html><title>Invented employer</title><h1>Careers</h1>"
        f'<iframe src="https://job-boards.greenhouse.io/embed/job_app?for={board}&token={job_id}" '
        'width="900" height="1400"></iframe>'
    ).encode()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(html)

        def log_message(self, *args: Any) -> None:
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_port}/"


def main(boards: list[str]) -> None:
    results: dict[str, Any] = {}
    with sync_playwright() as p, tempfile.TemporaryDirectory() as profile:
        context = p.chromium.launch_persistent_context(
            profile,
            channel="chromium",
            headless=True,
            args=[f"--disable-extensions-except={EXTENSION}", f"--load-extension={EXTENSION}"],
        )
        sw = worker(context)
        for given in boards:
            job_id, questions = first_job(given)
            board = given.partition(":")[0]
            plan = plan_for(questions)
            errors: list[str] = []
            page = context.new_page()
            page.on("pageerror", lambda error, seen=errors: seen.append(str(error)[:120]))
            page.goto(
                f"https://job-boards.greenhouse.io/{board}/jobs/{job_id}", wait_until="networkidle"
            )
            hosted = fill_and_check(page, sw, plan)
            hosted["attach"] = attach_probe(page)
            hosted["page_errors"] = errors
            page.close()

            page = context.new_page()
            page.goto(serve_embed(board, job_id), wait_until="networkidle")
            page.wait_for_timeout(2000)
            embedded = fill_and_check(page, sw, plan)
            page.close()
            results[board] = {"job": job_id, "hosted": hosted, "embedded": embedded}
        context.close()
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main(sys.argv[1:] or ["gitlab"])

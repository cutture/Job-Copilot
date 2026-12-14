"""Open each screen of the running app in Chromium, fail on page errors, save screenshots.

    COMPOSE_PROJECT_NAME=jc-branch WEB_PORT=8766 docker compose up -d --build
    python scripts/screenshot_app.py <screenshot-dir>     # the app at WEB_PORT, else 8766

It writes nothing: the browser is shown an invented Profile name, so the avatar shows initials
and no real name appears in the screenshots, and an invented Application, from screenshot_pack.json,
whose Pack is shown ready, being written, waiting and with no Pack. Job Postings is also shown with
an invented Watchlist, Check-ins, runs left and Matches, from screenshot_postings.json, and on first run.
Applications and the Funnel are shown with invented records, from screenshot_tracking.json, and
the Profile filled in with an invented one, from screenshot_profile.json. Eval Runs and Settings are
shown with invented runs and settings, from screenshot_settings.json, and the unsubscribe page with
its request answered here, so the link turns nothing off. Every request that would write to the
app is either answered here or stopped, and a stopped one fails the run. Run it against a branch's own Compose project. Screens are opened through the icon bar at a wide and a narrow window. It doesn't compare
pixels: look at the screenshots. Needs: pip install playwright && playwright install chromium
"""

import contextlib
import datetime
import json
import os
import pathlib
import sys

from playwright.sync_api import Route, sync_playwright
from playwright.sync_api import TimeoutError as PlaywrightTimeout

BASE = f"http://127.0.0.1:{os.environ.get('WEB_PORT', '8766')}"
# Each screen, with what it draws only once its reads are back, whatever the data.
PAGES = {
    # The first-run card, a Match, or postings not rated yet or Filtered.
    "Job Postings": lambda page: page.locator(".first-run, .match-row, .pending"),
    "Applications": lambda page: page.get_by_text("No Applications yet").or_(page.get_by_role("region", name="Summary")),
    "Funnel": lambda page: page.get_by_text("Stages by Source"),
    "Profile": lambda page: page.get_by_text("Facts About You"),
    "Eval Runs": lambda page: page.get_by_text("Run evals now"),
    "Settings": lambda page: page.get_by_text("Save cap"),
}
WIDTHS = {"wide": 1280, "narrow": 900}
INVENTED_NAME = "Alex Example"
INITIALS = "AE"
PACK = json.loads((pathlib.Path(__file__).parent / "screenshot_pack.json").read_text(encoding="utf-8"))
PACK_ID = PACK["application"]["id"]
POSTINGS = json.loads((pathlib.Path(__file__).parent / "screenshot_postings.json").read_text(encoding="utf-8"))
TRACKING = json.loads((pathlib.Path(__file__).parent / "screenshot_tracking.json").read_text(encoding="utf-8"))
# An unopened Pack due for deletion in three days, so its notice shows.
for row in TRACKING["applications"]:
    if row.pop("deletes_soon", False):
        row["deletes_on"] = (datetime.date.today() + datetime.timedelta(days=3)).isoformat()
TRACKING_SCREENS = ["Applications", "Funnel"]
PROFILE = json.loads((pathlib.Path(__file__).parent / "screenshot_profile.json").read_text(encoding="utf-8"))
SETTINGS = json.loads((pathlib.Path(__file__).parent / "screenshot_settings.json").read_text(encoding="utf-8"))
# Each screen, with the region it waits for before the screenshot.
CONFIG_SCREENS = {"Eval Runs": "Summary", "Settings": "Check-in email"}
# Job Postings with invented Matches, the best one selected; with its paste box and Check-ins open;
# then on first run. Each: the postings listed, and whether the header's boxes are opened.
POSTINGS_STATES = {
    "postings-matches": (POSTINGS["postings"], False),
    "postings-open": (POSTINGS["postings"], True),
    "postings-first-run": ([], False),
}
# An invented warning; the app's own wording comes from the API.
WAITING = "Our AI models couldn't write this Pack just now. We'll try again on its own."
# The Pack's states, shaped as the Application read returns them.
PACK_STATES = {
    "ready": PACK["pack"],
    "writing": PACK["pack"] | {"status": "generating", "resume": None, "cover_letter": None, "removed_claims": None},
    "waiting": PACK["pack"] | {"status": "waiting", "warning": WAITING, "resume": None, "cover_letter": None},
    "no-pack": None,
}


# Reads of the Profile come back with the invented name; a write is handed on, to the guard unless answered.
def invent_name(route: Route):
    if route.request.method != "GET":
        route.fallback()
        return
    response = route.fetch()
    route.fulfill(response=response, json=response.json() | {"name": INVENTED_NAME})


# Registered first, so it runs last: a request that would write to the app is stopped and fails the run.
def guard(errors: list[str], size: str):
    def stop_writes(route: Route):
        if route.request.method == "GET":
            route.continue_()
            return
        errors.append(f"{size}: stopped a {route.request.method} to {route.request.url}")
        route.abort()

    return stop_writes


# Answers each pattern with its JSON body, or its own handler, and removes exactly those on exit.
@contextlib.contextmanager
def answering(page, routes: dict):
    handlers = {
        pattern: answer if callable(answer) else (lambda body: lambda route: route.fulfill(json=body))(answer)
        for pattern, answer in routes.items()
    }
    for pattern, handler in handlers.items():
        page.route(pattern, handler)
    try:
        yield
    finally:
        for pattern, handler in handlers.items():
            page.unroute(pattern, handler)


def open_screen(page, name: str):
    page.get_by_role("navigation", name="Pages").get_by_role("button", name=name, exact=True).click()


# Opens a screen from the icon bar if named, waits for what it draws once loaded, saves it.
def shoot(page, path: pathlib.Path, ready, screen: str | None = None):
    if screen:
        open_screen(page, screen)
    ready.first.wait_for()
    # Off the icon bar and out of its focus, so its tooltip doesn't cover the cards.
    page.mouse.move(400, 0)
    page.evaluate("document.activeElement && document.activeElement.blur()")
    # Once the tooltip has faded out, and anything else moving has settled.
    # ponytail: a looping animation never settles, so after 5 s the shot is taken anyway.
    with contextlib.suppress(PlaywrightTimeout):
        page.wait_for_function("document.getAnimations().every((a) => a.playState !== 'running')", timeout=5000)
    page.screenshot(path=str(path), full_page=True)


# Opens the invented Application from the Applications list in each of its Pack's states.
def screenshot_pack(page, out: pathlib.Path, size: str):
    state = {"pack": None}
    routes = {
        "**/api/applications": [PACK["row"]],
        f"**/api/applications/{PACK_ID}": lambda route: route.fulfill(json=PACK["application"] | state),
        f"**/api/applications/{PACK_ID}/form-answers": PACK["form"],
    }
    title = f"{PACK['row']['title']}, {PACK['row']['employer']}"
    with answering(page, routes):
        for name, pack in PACK_STATES.items():
            state["pack"] = pack
            open_screen(page, "Applications")
            page.get_by_role("button", name=title).click()
            page.wait_for_load_state("networkidle")
            shoot(page, out / f"{size}-pack-{name}.png", page.get_by_role("heading", level=1, name=title))


# Job Postings with an invented Watchlist, Check-ins, runs left and Matches, in each state above.
def screenshot_postings(page, out: pathlib.Path, size: str):
    listed = {"postings": POSTINGS["postings"]}
    routes = {
        "**/api/search": POSTINGS["search"],
        "**/api/watchlist": POSTINGS["watchlist"],
        "**/api/check-ins": POSTINGS["check_ins"],
        "**/api/job-postings": lambda route: route.fulfill(json=listed["postings"]),
    }
    with answering(page, routes):
        for name, (postings, opened) in POSTINGS_STATES.items():
            listed["postings"] = postings
            page.reload()  # The app opens on Job Postings.
            page.get_by_role("region", name="Watchlist").wait_for()
            page.wait_for_load_state("networkidle")
            if opened:
                page.get_by_role("button", name="Paste a Job Posting").click()
                page.get_by_role("button", name=f"+{len(POSTINGS['check_ins']) - 1} more").click()
            shoot(page, out / f"{size}-{name}.png", page.get_by_role("region", name="Watchlist"))
    page.reload()
    page.wait_for_load_state("networkidle")


# Applications and the Funnel with invented records.
def screenshot_tracking(page, out: pathlib.Path, size: str):
    routes = {"**/api/applications": TRACKING["applications"], "**/api/funnel": TRACKING["funnel"]}
    with answering(page, routes):
        for name in TRACKING_SCREENS:
            path = out / f"{size}-tracking-{name.lower()}.png"
            shoot(page, path, page.get_by_role("region", name="Summary"), screen=name)


# The Profile filled in with an invented one, so no real resume or Evidence shows.
def screenshot_profile(page, out: pathlib.Path, size: str):
    with answering(page, {"**/api/profile": PROFILE}):  # Only this one goes: the invented name stays.
        page.reload()  # Read again, so the screen and the avatar both get the invented Profile.
        path = out / f"{size}-profile-filled.png"
        shoot(page, path, page.get_by_role("region", name="What We Understood"), screen="Profile")


# Eval Runs and Settings with invented runs and settings, then the unsubscribe page.
def screenshot_config(page, out: pathlib.Path, size: str):
    routes = {
        "**/api/eval-runs": SETTINGS["eval_runs"],
        f"**/api/eval-runs/{SETTINGS['eval_run']['id']}": SETTINGS["eval_run"],
        "**/api/kept-claims": SETTINGS["kept_claims"],
        "**/api/eval-plan": SETTINGS["eval_plan"],
        "**/api/model-recommendations": SETTINGS["recommendations"],
        "**/api/spending": SETTINGS["spending"],
        "**/api/model-settings": SETTINGS["model_settings"],
        "**/api/step-models": SETTINGS["step_models"],
        "**/api/check-in-email": SETTINGS["check_in_email"],
        # The unsubscribe page's request is answered here, so nothing is turned off.
        "**/api/check-in-email/unsubscribe/*": {},
    }
    with answering(page, routes):
        page.reload()  # The spending banner reads its figures again too.
        for name, region in CONFIG_SCREENS.items():
            slug = name.lower().replace(" ", "-")
            shoot(page, out / f"{size}-config-{slug}.png", page.get_by_role("region", name=region), screen=name)
        page.goto(f"{BASE}/unsubscribe/invented-token")
        shoot(page, out / f"{size}-unsubscribe.png", page.get_by_text("Check-in emails are off"))
    page.goto(BASE)
    page.wait_for_load_state("networkidle")


def main():
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    out = pathlib.Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    errors = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for size, width in WIDTHS.items():
            page = browser.new_page(viewport={"width": width, "height": 900})
            page.route("**/api/**", guard(errors, size))
            page.route("**/api/profile", invent_name)
            page.on("pageerror", lambda e, s=size: errors.append(f"{s}: {e}"))
            page.on("console", lambda m, s=size: errors.append(f"{s}: {m.text}") if m.type == "error" else None)
            page.goto(BASE)
            for name, ready in PAGES.items():
                slug = name.lower().replace(" ", "-")
                shoot(page, out / f"{size}-{slug}.png", ready(page), screen=name)
            screenshot_pack(page, out, size)
            screenshot_tracking(page, out, size)
            screenshot_profile(page, out, size)
            screenshot_config(page, out, size)
            screenshot_postings(page, out, size)
            if page.get_by_role("button", name="Your Profile").inner_text().strip() != INITIALS:
                errors.append(f"{size}: the avatar doesn't show the Profile name's initials")
            page.close()
        browser.close()
    for error in errors:
        print(error, file=sys.stderr)
    shown = f"{len(PAGES)} screens, {len(PACK_STATES)} Pack states, {len(POSTINGS_STATES)} Job Postings states, {len(TRACKING_SCREENS)} tracking screens, the filled-in Profile, {len(CONFIG_SCREENS)} configuration screens and the unsubscribe page at {len(WIDTHS)} widths"
    print(f"{'FAILED' if errors else 'passed'}: {shown}, saved to {out}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())

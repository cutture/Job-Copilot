"""Open each screen of the running app in Chromium, fail on page errors, save screenshots.

    COMPOSE_PROJECT_NAME=jc-branch WEB_PORT=8766 docker compose up -d --build
    python scripts/screenshot_app.py <screenshot-dir>     # the app at WEB_PORT, else 8766

Run it against a branch's own Compose project, never the owner's: it gives an empty Profile an
invented name so the avatar shows initials. A Profile that already has a name is left alone.
Screens are opened through the icon bar at a wide and a narrow window. It doesn't compare pixels:
look at the screenshots. Needs: pip install playwright && playwright install chromium
"""

import json
import os
import pathlib
import sys
import urllib.request

from playwright.sync_api import sync_playwright

BASE = f"http://127.0.0.1:{os.environ.get('WEB_PORT', '8766')}"
PAGES = ["Job Postings", "Applications", "Funnel", "Profile", "Eval Runs", "Settings"]
WIDTHS = {"wide": 1280, "narrow": 900}
INVENTED_NAME = "Alex Example"
# What the Profile save takes; the rest of what the Profile read returns is left out.
PREFERENCES = [
    "name", "contact", "accent_colour", "custom_sections", "show_photo", "work_authorization",
    "lives_in", "education", "languages", "seniority", "roles", "work_type", "min_pay",
    "location_arrangements", "location_places", "search_window_days",
]


def give_empty_profile_a_name() -> str:
    with urllib.request.urlopen(f"{BASE}/api/profile") as response:
        profile = json.load(response)
    if profile.get("name"):
        return profile["name"]
    body = {key: profile[key] for key in PREFERENCES if key in profile} | {"name": INVENTED_NAME}
    request = urllib.request.Request(
        f"{BASE}/api/profile", json.dumps(body).encode(), {"Content-Type": "application/json"}, method="PUT"
    )
    urllib.request.urlopen(request).close()
    return INVENTED_NAME


def main():
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    out = pathlib.Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    words = give_empty_profile_a_name().split()
    initials = (words[0][0] + (words[-1][0] if len(words) > 1 else "")).upper()
    errors = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for size, width in WIDTHS.items():
            page = browser.new_page(viewport={"width": width, "height": 900})
            page.on("pageerror", lambda e, s=size: errors.append(f"{s}: {e}"))
            page.on("console", lambda m, s=size: errors.append(f"{s}: {m.text}") if m.type == "error" else None)
            page.goto(BASE)
            for name in PAGES:
                page.get_by_role("navigation", name="Pages").get_by_role("button", name=name, exact=True).click()
                page.get_by_role("heading", level=1, name=name).wait_for()
                page.wait_for_load_state("networkidle")
                slug = name.lower().replace(" ", "-")
                page.screenshot(path=str(out / f"{size}-{slug}.png"), full_page=True)
            if page.get_by_role("button", name="Your Profile").inner_text().strip() != initials:
                errors.append(f"{size}: the avatar doesn't show the Profile name's initials")
            page.close()
        browser.close()
    for error in errors:
        print(error, file=sys.stderr)
    print(f"{'FAILED' if errors else 'passed'}: {len(PAGES)} screens at {len(WIDTHS)} widths, saved to {out}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())

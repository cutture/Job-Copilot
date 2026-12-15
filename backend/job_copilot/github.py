"""Public GitHub repositories as Evidence.

Only GitHub's public API is called, with no token, so only public repositories can be read, and
nothing is ever written to GitHub. Each repository becomes one unconfirmed Evidence item.
"""

import re
from datetime import datetime
from typing import Any
from uuid import UUID

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, field_validator

from job_copilot.db import UserId, connect
from job_copilot.profile import (
    MAX_ITEM_LENGTH,
    Profile,
    ensure_profile,
    get_profile,
    strip_controls,
)

router = APIRouter()

# GitHub's own rule: letters, digits and single hyphens, not at either end, at most 39.
USERNAME = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38}")
# The most recently updated repositories read; older ones are left out.
MOST_REPOSITORIES = 30
# Shown in an item for a repository with no description, which the panel asks to fill in.
NO_DESCRIPTION = "(no description)"
TIMEOUT_SECONDS = 15


class Unavailable(Exception):
    """GitHub couldn't be read: it refused, limited us, or didn't answer."""


class NoSuchUser(Exception):
    pass


class Moved(Exception):
    """The account was renamed; GitHub points to the new name."""


def fetch_repos(username: str) -> list[dict[str, Any]]:
    """The one way the app calls GitHub. Tests replace it with saved responses."""
    try:
        response = httpx.get(
            f"https://api.github.com/users/{username}/repos",
            params={"type": "owner", "sort": "pushed", "per_page": 100},
            headers={"Accept": "application/vnd.github+json", "User-Agent": "Job-Copilot"},
            timeout=TIMEOUT_SECONDS,
            follow_redirects=False,
        )
    except httpx.HTTPError as error:
        raise Unavailable from error
    if response.status_code == 404:
        raise NoSuchUser
    if response.status_code in (301, 302, 307, 308):
        raise Moved
    if response.status_code != 200:
        raise Unavailable
    repos = response.json()
    if not isinstance(repos, list):
        raise Unavailable
    return [r for r in repos if isinstance(r, dict)]


def item_text(repo: dict[str, Any]) -> str:
    """One Evidence item from a repository's public details, written without a model. Once
    confirmed it's Evidence like any other, so it reaches rating and Pack prompts."""
    parts = [f"GitHub project {repo['name']}"]
    description = " ".join((repo.get("description") or "").split())
    parts[0] += f": {description.rstrip('.')}." if description else f" {NO_DESCRIPTION}."
    if repo.get("language"):
        parts.append(f"Language: {repo['language']}.")
    if repo.get("topics"):
        parts.append(f"Topics: {', '.join(map(str, repo['topics']))}.")
    if repo.get("pushed_at"):
        updated = datetime.fromisoformat(repo["pushed_at"].replace("Z", "+00:00"))
        parts.append(f"Last updated {updated:%b %Y}.")
    # Repository details are someone else's text: cleaned like any other Evidence.
    text = strip_controls(" ".join(parts))
    return text if len(text) <= MAX_ITEM_LENGTH else text[: MAX_ITEM_LENGTH - 1] + "…"


class GitHubAccount(BaseModel):
    username: str

    @field_validator("username")
    @classmethod
    def _github_username(cls, value: str) -> str:
        value = value.strip().removeprefix("@")
        if not USERNAME.fullmatch(value):
            raise ValueError("Enter a GitHub username, like octocat.")
        return value


def _read(user_id: UUID, username: str) -> Profile:
    """Add an unconfirmed item for each public repository not seen before."""
    try:
        repos = fetch_repos(username)
    except NoSuchUser as error:
        raise HTTPException(
            422,
            f"GitHub has no user named {username}. "
            "Check the username's spelling, then Connect again.",
        ) from error
    except Moved as error:
        raise HTTPException(
            422, f"GitHub says {username} moved. Enter the account's new username."
        ) from error
    except Unavailable as error:
        raise HTTPException(
            503,
            "GitHub couldn't be read just now. It limits reads without a login to 60 an hour, "
            "so try again later.",
        ) from error
    own = [r for r in repos if not r.get("fork") and not r.get("private")][:MOST_REPOSITORIES]
    with connect() as conn:
        ensure_profile(conn, user_id)
        conn.execute(
            "UPDATE profiles SET github_username = %s WHERE user_id = %s", (username, user_id)
        )
        skipped: Any = conn.execute(
            "SELECT github_skipped FROM profiles WHERE user_id = %s", (user_id,)
        ).fetchone()
        for repo in own:
            if repo["full_name"] in skipped["github_skipped"]:
                continue
            # An item already here, edited or not, is left as it is.
            conn.execute(
                """INSERT INTO evidence (user_id, origin, text, github_repo)
                   VALUES (%s, 'github', %s, %s)
                   ON CONFLICT (user_id, github_repo) WHERE github_repo IS NOT NULL DO NOTHING""",
                (user_id, item_text(repo), repo["full_name"]),
            )
    return get_profile(user_id)


@router.post("/api/github")
def connect_github(account: GitHubAccount, user_id: UserId) -> Profile:
    return _read(user_id, account.username)


@router.post("/api/github/refresh")
def refresh_github(user_id: UserId) -> Profile:
    with connect() as conn:
        ensure_profile(conn, user_id)
        row: Any = conn.execute(
            "SELECT github_username FROM profiles WHERE user_id = %s", (user_id,)
        ).fetchone()
    if not row["github_username"]:
        raise HTTPException(409, "Connect a GitHub username first.")
    return _read(user_id, row["github_username"])


@router.delete("/api/github")
def disconnect_github(user_id: UserId) -> Profile:
    """Forget the username. Confirmed GitHub items stay; unconfirmed ones go, as with a resume."""
    with connect() as conn:
        ensure_profile(conn, user_id)
        conn.execute(
            "DELETE FROM evidence WHERE user_id = %s AND origin = 'github' AND NOT confirmed",
            (user_id,),
        )
        conn.execute("UPDATE profiles SET github_username = NULL WHERE user_id = %s", (user_id,))
    return get_profile(user_id)

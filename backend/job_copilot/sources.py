"""Sources: one small adapter per job board, each declaring its rules.

The search job enforces the declared rules centrally. The app only calls each board's public
API at fixed hosts, so a pasted careers URL is read for its board name and never fetched.
"""

import html
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from html.parser import HTMLParser
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx

from job_copilot.profile import strip_controls

FETCH_TIMEOUT_SECONDS = 15
MAX_POSTING_LENGTH = 100_000
MAX_TITLE_LENGTH = 120
TOKEN = re.compile(r"^[A-Za-z0-9_-]{1,100}$")


def fetch_json(url: str) -> Any:
    """The one way the app calls a Source. Tests replace it with saved responses."""
    response = httpx.get(url, timeout=FETCH_TIMEOUT_SECONDS, follow_redirects=False)
    response.raise_for_status()
    return response.json()


@dataclass(frozen=True)
class Board:
    source: str
    api_host: str
    token: str


@dataclass(frozen=True)
class SourcePosting:
    external_id: str
    title: str
    location: str
    text: str
    # The original publish date, or None when the Source doesn't provide one.
    posted_on: date | None
    # As the Source gives it; the search job keeps only https links.
    apply_url: str
    # A job feed names each posting's employer and credit link; a board's come from the board.
    employer: str | None = None
    credit_url: str | None = None


class _PlainText(HTMLParser):
    BLOCKS = {"p", "br", "li", "ul", "ol", "div", "h1", "h2", "h3", "h4", "tr"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def plain_text(markup: str) -> str:
    parser = _PlainText()
    parser.feed(markup)
    parser.close()
    lines = (" ".join(line.split()) for line in "".join(parser.parts).splitlines())
    return "\n".join(line for line in lines if line)


class Greenhouse:
    source = "Greenhouse"
    # One employer's board, added to the Watchlist by its careers URL.
    reads_careers_urls = True
    date_field = "first_published"
    # ponytail: Greenhouse publishes no polling limit; 15 minutes keeps repeat searches polite.
    poll_interval = timedelta(minutes=15)
    # Shown after the employer: "Northwind Labs on Greenhouse job board".
    credit_text = "on Greenhouse job board"
    # The Apply link opens the posting on the employer's own board.
    apply_url_field = "absolute_url"
    # A posting gone from the board's list has closed.
    expires_when_missing = True
    HOSTS = {
        "boards.greenhouse.io": "boards-api.greenhouse.io",
        "job-boards.greenhouse.io": "boards-api.greenhouse.io",
        "boards.eu.greenhouse.io": "boards-api.eu.greenhouse.io",
        "job-boards.eu.greenhouse.io": "boards-api.eu.greenhouse.io",
    }

    def board(self, url: str) -> Board | None:
        parts = urlsplit(url.strip())
        api_host = self.HOSTS.get(parts.hostname or "")
        if parts.scheme != "https" or api_host is None:
            return None
        segments = [s for s in parts.path.split("/") if s]
        if segments[:2] == ["embed", "job_board"]:
            token = parse_qs(parts.query).get("for", [""])[0]
        else:
            token = segments[0] if segments else ""
        return Board(self.source, api_host, token) if TOKEN.match(token) else None

    def _api(self, board: Board) -> str:
        return f"https://{board.api_host}/v1/boards/{board.token}"

    def employer_name(self, board: Board) -> str:
        name = strip_controls(str(fetch_json(self._api(board)).get("name") or ""))
        return name[:MAX_TITLE_LENGTH] or board.token

    def credit_url(self, board: Board) -> str:
        host = (
            "job-boards.eu.greenhouse.io"
            if ".eu." in board.api_host
            else "job-boards.greenhouse.io"
        )
        return f"https://{host}/{board.token}"

    def questions(self, board: Board, external_id: str) -> dict[str, Any]:
        """The job's application form: its questions, and its compliance and demographic ones."""
        found: dict[str, Any] = fetch_json(f"{self._api(board)}/jobs/{external_id}?questions=true")
        return found

    def closed(self, external_ids: list[str]) -> set[str]:
        """Greenhouse postings close by leaving the board's list, so none are asked about."""
        return set()

    def note(self, roles: list[str]) -> str | None:
        """A board is searched whole, so roles never limit it."""
        return None

    def postings(self, board: Board, roles: list[str] | None = None) -> list[SourcePosting]:
        answer = fetch_json(f"{self._api(board)}/jobs?content=true")
        postings = []
        for job in answer.get("jobs") or []:
            title = strip_controls(str(job.get("title") or ""))[:MAX_TITLE_LENGTH]
            if not title or job.get("id") is None:
                continue
            location = strip_controls(str((job.get("location") or {}).get("name") or ""))
            body = plain_text(html.unescape(str(job.get("content") or "")))
            text = "\n".join(part for part in (title, location, body) if part)
            postings.append(
                SourcePosting(
                    external_id=str(job["id"]),
                    title=title,
                    location=location,
                    text=text.replace(chr(0), "")[:MAX_POSTING_LENGTH],
                    posted_on=_date(job.get(self.date_field)),
                    apply_url=str(job.get(self.apply_url_field) or ""),
                )
            )
        return postings


def _date(value: Any) -> date | None:
    try:
        return datetime.fromisoformat(value).date() if isinstance(value, str) else None
    except ValueError:
        return None


PERIODS = {"yearly": "a year", "monthly": "a month", "weekly": "a week", "hourly": "an hour"}


def _salary(job: dict[str, Any]) -> str | None:
    """Jobicy's pay as a line the Filter's minimum-pay check can read."""
    bounds = [
        f"{value:,.0f}"
        for value in (job.get("salaryMin"), job.get("salaryMax"))
        if isinstance(value, int | float) and value > 0
    ]
    if not bounds:
        return None
    currency = strip_controls(str(job.get("salaryCurrency") or ""))
    period = PERIODS.get(str(job.get("salaryPeriod") or ""), "")
    pay = "–".join(dict.fromkeys(bounds))
    return " ".join(part for part in ("Salary:", pay, currency, period) if part)


class Jobicy:
    """Remote jobs from many employers, through Jobicy's free public API.

    Source test, checked 2026-12-02 against the API docs (updated 26 Nov 2026), the API README and
    the Terms of Service (updated Sep 2026). The API docs allow storing and processing job data
    and using AI on it, with Jobicy credited as the source with a clickable link, and never
    presenting listings as your own. The general Terms' limits on derivative works and
    redistribution don't name the API, and they exempt "our official API under its terms".
    """

    source = "Jobicy"
    # A job feed, added to the Watchlist as a whole rather than by a careers URL.
    reads_careers_urls = False
    date_field = "pubDate"
    # Jobicy: start a new automated pass "no more than once per hour".
    poll_interval = timedelta(hours=1)
    # Shown after the employer: "Northwind Labs via Jobicy".
    credit_text = "via Jobicy"
    # The free API's url is the job's page on Jobicy, so Apply stays on Jobicy, as its terms ask.
    apply_url_field = "url"
    # The feed lists only the newest jobs, so a missing one hasn't closed: Jobicy is asked.
    expires_when_missing = False
    API = "https://jobicy.com/api/jobs"
    HOST = "jobicy.com"
    # Each kept posting may be rated, so one search asks for this many.
    COUNT = 50
    # Jobicy's status check takes at most this many IDs a call.
    STATUS_BATCH = 100
    # Jobicy's tag is 2 to 140 characters; commas mean any of them.
    MAX_TAG = 140
    BOARD = Board("Jobicy", HOST, "remote-jobs")

    def board(self, url: str) -> Board | None:
        return None

    def employer_name(self, board: Board) -> str:
        return "Jobicy"

    def credit_url(self, board: Board) -> str:
        return f"https://{self.HOST}/"

    def _cleaned(self, roles: list[str]) -> list[str]:
        cleaned = (" ".join(re.sub(r'[,"]', " ", strip_controls(r)).split()) for r in roles)
        return [role for role in cleaned if role]

    def tag(self, roles: list[str]) -> str:
        """The Profile's roles as Jobicy's "any of these" keyword list."""
        tag = ""
        for role in self._cleaned(roles):
            joined = f"{tag}, {role}" if tag else role
            if len(joined) <= self.MAX_TAG:
                tag = joined
        return tag

    def note(self, roles: list[str]) -> str | None:
        """Says when some roles didn't fit in Jobicy's keyword limit."""
        wanted = len(self._cleaned(roles))
        used = len(self.tag(roles).split(", ")) if self.tag(roles) else 0
        if used >= wanted:
            return None
        return (
            f"Jobicy searched {used} of your {wanted} roles: it takes at most "
            f"{self.MAX_TAG} characters of role names. Shorten or remove some to search them all."
        )

    def postings(self, board: Board, roles: list[str] | None = None) -> list[SourcePosting]:
        tag = self.tag(roles or [])
        if len(tag) < 2:
            raise ValueError("Jobicy is searched by the roles in your Profile.")
        answer = fetch_json(f"{self.API}?{urlencode({'count': self.COUNT, 'tag': tag})}")
        today = datetime.now(UTC).date()
        postings = []
        for job in answer.get("jobs") or []:
            title = strip_controls(str(job.get("jobTitle") or ""))[:MAX_TITLE_LENGTH]
            url = str(job.get(self.apply_url_field) or "")
            if not title or job.get("id") is None or urlsplit(url).hostname != self.HOST:
                continue
            expires = _date(job.get("expiryDate"))
            if expires and expires < today:
                continue
            location = " ".join(strip_controls(str(job.get("jobGeo") or "")).split()) or "Anywhere"
            kinds = ", ".join(strip_controls(str(k)) for k in job.get("jobType") or [])
            level = strip_controls(str(job.get("jobLevel") or ""))
            body = plain_text(html.unescape(str(job.get("jobDescription") or "")))
            lines = [
                title,
                f"Location: {location}",
                f"Type: {kinds}" if kinds else "",
                f"Level: {level}" if level else "",
                _salary(job) or "",
                body,
            ]
            text = "\n".join(line for line in lines if line).replace(chr(0), "")
            employer = strip_controls(str(job.get("companyName") or ""))[:MAX_TITLE_LENGTH]
            postings.append(
                SourcePosting(
                    external_id=str(job["id"]),
                    title=title,
                    location=location,
                    text=text[:MAX_POSTING_LENGTH],
                    posted_on=_date(job.get(self.date_field)),
                    apply_url=url,
                    employer=employer or None,
                    credit_url=url,
                )
            )
        return postings

    def closed(self, external_ids: list[str]) -> set[str]:
        """The postings Jobicy says have closed: expired, filled or past their expiry date.

        "unknown" isn't treated as closed, as Jobicy asks.
        """
        ids = [i for i in external_ids if i.isdigit()]
        found: set[str] = set()
        for start in range(0, len(ids), self.STATUS_BATCH):
            batch = ",".join(ids[start : start + self.STATUS_BATCH])
            answer = fetch_json(f"{self.API}/status?{urlencode({'ids': batch})}")
            found |= {
                str(job.get("id"))
                for job in answer.get("jobs") or []
                if job.get("status") == "closed"
            }
        return found


Adapter = Greenhouse | Jobicy
GREENHOUSE = Greenhouse()
JOBICY = Jobicy()
ADAPTERS: dict[str, Adapter] = {GREENHOUSE.source: GREENHOUSE, JOBICY.source: JOBICY}


def find_board(url: str) -> Board | None:
    for adapter in ADAPTERS.values():
        board = adapter.board(url)
        if board:
            return board
    return None

"""Sources: one small adapter for each kind of Source, each declaring its rules.

The search job enforces the declared rules centrally. The app only calls each source's public
API at fixed hosts, so a pasted careers URL is read for its source name and never fetched.
"""

import html
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from html.parser import HTMLParser
from typing import Any
from urllib.parse import SplitResult, parse_qs, urlencode, urlsplit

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
class Source:
    adapter: str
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
    # A job feed names each posting's employer and credit link; an employer's Source gives its own.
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


class EmployerSource:
    """An employer's Source, added to the Watchlist by its careers URL and listed whole."""

    source: str
    reads_careers_urls = True
    # A feed asks about held postings from this many recent days; None asks about them all.
    status_days: int | None = None
    # ponytail: these Sources publish no polling limit; 15 minutes keeps repeat searches polite.
    poll_interval = timedelta(minutes=15)
    # A posting gone from the Source's list has closed.
    expires_when_missing = True
    # The Source's terms ask for copies to be deleted if it withdraws access.
    licensed = False
    # Careers page host -> API host.
    HOSTS: dict[str, str] = {}
    # A Source whose employers also get their own subdomain, e.g. northwind-labs.recruitee.com,
    # with the API host for one ("{token}" is the employer's subdomain).
    SUBDOMAINS_OF: str | None = None
    SUBDOMAIN_API_HOST = ""
    # The Source's own subdomains, never an employer's.
    RESERVED: frozenset[str] = frozenset()

    def source_at(self, url: str) -> Source | None:
        parts = urlsplit(url.strip())
        host = parts.hostname or ""
        if parts.scheme != "https":
            return None
        if host in self.HOSTS:
            token = self._token(parts)
            api_host = self.HOSTS[host]
        elif self.SUBDOMAINS_OF and host.endswith(f".{self.SUBDOMAINS_OF}"):
            token = host.removesuffix(f".{self.SUBDOMAINS_OF}")
            api_host = self.SUBDOMAIN_API_HOST.format(token=token)
            if token in self.RESERVED:
                return None
        else:
            return None
        return Source(self.source, api_host, token) if TOKEN.match(token) else None

    def _token(self, parts: SplitResult) -> str:
        segments = [s for s in parts.path.split("/") if s]
        return segments[0] if segments else ""

    def employer_name(self, source: Source) -> str:
        return self._name_from_url(source)

    def _name_from_url(self, source: Source) -> str:
        """The name in the careers URL, tidied: "northwind-labs" -> "Northwind Labs"."""
        words = " ".join(re.split(r"[-_]+", source.token)).strip()
        return words.title() if words == words.lower() and " " in words else words

    def _named(self, name: Any, source: Source) -> str:
        """The name the Source gives, or else the one in the careers URL."""
        return _title(name) or self._name_from_url(source)

    def closed(self, external_ids: list[str]) -> set[str]:
        """An employer's Source closes postings by leaving them off its list, so none are asked."""
        return set()

    def note(self, roles: list[str]) -> str | None:
        """A source is searched whole, so roles never limit it."""
        return None


class Greenhouse(EmployerSource):
    source = "Greenhouse"
    date_field = "first_published"
    # Shown after the employer: "Northwind Labs on Greenhouse job board".
    credit_text = "on Greenhouse job board"
    # The Apply link opens the posting on the employer's own careers page.
    apply_url_field = "absolute_url"
    HOSTS = {
        "boards.greenhouse.io": "boards-api.greenhouse.io",
        "job-boards.greenhouse.io": "boards-api.greenhouse.io",
        "boards.eu.greenhouse.io": "boards-api.eu.greenhouse.io",
        "job-boards.eu.greenhouse.io": "boards-api.eu.greenhouse.io",
    }

    def _token(self, parts: SplitResult) -> str:
        if [s for s in parts.path.split("/") if s][:2] == ["embed", "job_board"]:
            return parse_qs(parts.query).get("for", [""])[0]
        return super()._token(parts)

    def _api(self, source: Source) -> str:
        return f"https://{source.api_host}/v1/boards/{source.token}"

    def employer_name(self, source: Source) -> str:
        return self._named(fetch_json(self._api(source)).get("name"), source)

    def credit_url(self, source: Source) -> str:
        host = (
            "job-boards.eu.greenhouse.io"
            if ".eu." in source.api_host
            else "job-boards.greenhouse.io"
        )
        return f"https://{host}/{source.token}"

    def form(self, api_host: object, token: object, external_id: object) -> dict[str, Any] | None:
        """A saved posting's application form, or None when what was saved can't make a safe
        URL. The parts are checked again before they do: a known Greenhouse API host, a valid
        source token and a job number."""
        job = str(external_id or "")
        if (
            api_host not in set(self.HOSTS.values())
            or not TOKEN.match(str(token or ""))
            or not (job.isascii() and job.isdigit())
        ):
            return None
        return self.questions(Source(self.source, str(api_host), str(token)), job)

    def questions(self, source: Source, external_id: str) -> dict[str, Any]:
        """The job's application form: its questions, and its compliance and demographic ones."""
        found: dict[str, Any] = fetch_json(f"{self._api(source)}/jobs/{external_id}?questions=true")
        return found

    def postings(self, source: Source, roles: list[str] | None = None) -> list[SourcePosting]:
        answer = fetch_json(f"{self._api(source)}/jobs?content=true")
        postings = []
        for job in answer.get("jobs") or []:
            title = _title(job.get("title"))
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


# Pay periods in the spellings Sources use: Jobicy's "yearly", Recruitee's "year".
PERIODS = {
    **dict.fromkeys(("yearly", "year"), "a year"),
    **dict.fromkeys(("monthly", "month"), "a month"),
    **dict.fromkeys(("weekly", "week"), "a week"),
    **dict.fromkeys(("daily", "day"), "a day"),
    **dict.fromkeys(("hourly", "hour"), "an hour"),
}


def _pay_line(low: Any, high: Any, currency: Any, period: str) -> str:
    """A pay range as a line the Filter's minimum-pay check can read, or "" without one."""
    bounds = [
        f"{value:,.0f}" for value in (low, high) if isinstance(value, int | float) and value > 0
    ]
    if not bounds:
        return ""
    pay = "–".join(dict.fromkeys(bounds))
    return " ".join(part for part in ("Salary:", pay, _one_line(currency), period) if part)


def _salary(job: dict[str, Any]) -> str:
    """Jobicy's pay."""
    period = PERIODS.get(str(job.get("salaryPeriod") or ""), "")
    return _pay_line(job.get("salaryMin"), job.get("salaryMax"), job.get("salaryCurrency"), period)


def _one_line(value: Any) -> str:
    """A short field as one tidy line, with control characters removed."""
    return " ".join(strip_controls(str(value or "")).split())


def _line(label: str, value: str | None) -> str:
    return f"{label}: {value}" if value else ""


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _employer_posting(
    *,
    external_id: str,
    title: str,
    places: list[str],
    workplace: str | None,
    kind: str | None,
    salary: str,
    body: list[str],
    posted_on: date | None,
    apply_url: str,
) -> SourcePosting:
    """An employer's posting in the shared layout: title, Location, Workplace, Type, Salary, body.

    Every place goes on the Location line, because Filter reads locations from the text.
    """
    lines = [
        title,
        _line("Location", "; ".join(places)),
        _line("Workplace", workplace),
        _line("Type", kind),
        salary,
        *body,
    ]
    text = "\n".join(line for line in lines if line).replace(chr(0), "")
    return SourcePosting(
        external_id=external_id,
        title=title,
        location=places[0] if places else "",
        text=text[:MAX_POSTING_LENGTH],
        posted_on=posted_on,
        apply_url=apply_url,
    )


class Ashby(EmployerSource):
    """An employer's Source on Ashby, through its public job posting API.

    Source test, checked 2026-12-03 against the job posting API docs (updated 23 Oct 2026), the
    Customer Terms of Service (updated 29 Sep 2025) and the AI Terms (updated 2 Dec 2026). The
    public API needs no key, and the terms are silent on reading, storing or rating public
    postings. Their one restrictive line bars customers from accessing the Service "to build a
    competitive product"; a person's own job search doesn't compete with an applicant tracker.
    """

    source = "Ashby"
    date_field = "publishedAt"
    # Shown after the employer: "Northwind Labs on Ashby job board".
    credit_text = "on Ashby job board"
    # The Apply link opens the posting on the employer's own careers page.
    apply_url_field = "jobUrl"
    HOSTS = {"jobs.ashbyhq.com": "api.ashbyhq.com"}
    WORKPLACES = {"OnSite": "On-site", "Remote": "Remote", "Hybrid": "Hybrid"}
    TYPES = {
        "FullTime": "Full-time",
        "PartTime": "Part-time",
        "Intern": "Internship",
        "Contract": "Contract",
        "Temporary": "Temporary",
    }

    def credit_url(self, source: Source) -> str:
        return f"https://jobs.ashbyhq.com/{source.token}"

    def _place(self, name: Any, address: Any) -> str:
        """A location's name, with any city, region or country its address adds in brackets."""
        name = _one_line(name)
        parts = _dict(_dict(address).get("postalAddress"))
        extras = [
            part
            for part in dict.fromkeys(
                _one_line(parts.get(key))
                for key in ("addressLocality", "addressRegion", "addressCountry")
            )
            if part and part.lower() not in name.lower()
        ]
        if not name:
            return ", ".join(extras)
        return f"{name} ({', '.join(extras)})" if extras else name

    def postings(self, source: Source, roles: list[str] | None = None) -> list[SourcePosting]:
        answer = fetch_json(
            f"https://{source.api_host}/posting-api/job-board/{source.token}?includeCompensation=true"
        )
        postings = []
        for job in answer.get("jobs") or []:
            title = _title(job.get("title"))
            if not title or not job.get("id") or job.get("isListed") is False:
                continue
            locations = [job, *filter(None, map(_dict, job.get("secondaryLocations") or []))]
            places = dict.fromkeys(
                self._place(x.get("location"), x.get("address")) for x in locations
            )
            # Pay shows only when the employer chose to show it.
            shown = job.get("shouldDisplayCompensationOnJobPostings") is True
            summary = _dict(job.get("compensation")).get("scrapeableCompensationSalarySummary")
            postings.append(
                _employer_posting(
                    external_id=str(job["id"]),
                    title=title,
                    places=[place for place in places if place],
                    workplace=self.WORKPLACES.get(str(job.get("workplaceType"))),
                    kind=self.TYPES.get(str(job.get("employmentType"))),
                    salary=_line("Salary", _one_line(summary) if shown else ""),
                    body=[plain_text(str(job.get("descriptionHtml") or ""))],
                    posted_on=_date(job.get(self.date_field)),
                    apply_url=str(job.get(self.apply_url_field) or ""),
                )
            )
        return postings


class Lever(EmployerSource):
    """An employer's Source on Lever, through its public Postings API.

    Source test, checked 2026-12-03 against the Postings API README and the Terms of Service
    (updated 25 Aug 2023). The public API needs no key for reading, and its README says
    published postings "may be scraped by third parties". The Terms are a customer agreement
    and say nothing about reading, storing or rating public postings.
    """

    source = "Lever"
    date_field = "createdAt"
    # Shown after the employer: "Northwind Labs on Lever job board".
    credit_text = "on Lever job board"
    # The Apply link opens the posting on the employer's own careers page.
    apply_url_field = "hostedUrl"
    HOSTS = {"jobs.lever.co": "api.lever.co", "jobs.eu.lever.co": "api.eu.lever.co"}
    WORKPLACES = {"on-site": "On-site", "remote": "Remote", "hybrid": "Hybrid"}
    # Lever's salaryRange.interval values.
    INTERVALS = {
        "per-year-salary": "a year",
        "per-month-salary": "a month",
        "per-week-salary": "a week",
        "per-day-wage": "a day",
        "per-hour-wage": "an hour",
    }

    def credit_url(self, source: Source) -> str:
        host = "jobs.eu.lever.co" if ".eu." in source.api_host else "jobs.lever.co"
        return f"https://{host}/{source.token}"

    def _posted_on(self, value: Any) -> date | None:
        """Lever's createdAt is milliseconds since 1970."""
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            return None
        try:
            return datetime.fromtimestamp(value / 1000, UTC).date()
        except (OverflowError, OSError, ValueError):
            return None

    def postings(self, source: Source, roles: list[str] | None = None) -> list[SourcePosting]:
        answer = fetch_json(f"https://{source.api_host}/v0/postings/{source.token}?mode=json")
        postings = []
        for job in answer if isinstance(answer, list) else []:
            title = _title(job.get("text"))
            if not title or not job.get("id"):
                continue
            categories = _dict(job.get("categories"))
            # Every place the posting lists, or its one location when it lists none.
            places = _known(
                list(map(_one_line, categories.get("allLocations") or [categories.get("location")]))
            )
            pay = _dict(job.get("salaryRange"))
            sections = [
                part
                for item in map(_dict, job.get("lists") or [])
                for part in (
                    _one_line(item.get("text")),
                    plain_text(f"<ul>{item.get('content') or ''}</ul>"),
                )
            ]
            postings.append(
                _employer_posting(
                    external_id=str(job["id"]),
                    title=title,
                    places=places,
                    workplace=self.WORKPLACES.get(str(job.get("workplaceType"))),
                    kind=_one_line(categories.get("commitment")),
                    salary=_pay_line(
                        pay.get("min"),
                        pay.get("max"),
                        pay.get("currency"),
                        self.INTERVALS.get(str(pay.get("interval")), ""),
                    ),
                    body=[
                        plain_text(str(job.get("description") or "")),
                        *sections,
                        plain_text(str(job.get("additional") or "")),
                    ],
                    posted_on=self._posted_on(job.get(self.date_field)),
                    apply_url=str(job.get(self.apply_url_field) or ""),
                )
            )
        return postings


class Jobicy:
    """Remote jobs from many employers, through Jobicy's free public API.

    Source test, checked 2026-12-02 against the API docs (updated 26 Nov 2026), the API README and
    the Terms of Service (updated Sep 2026). The API docs allow storing and processing job data
    and using AI on it, with Jobicy credited as the source with a clickable link, and never
    presenting listings as your own. The general Terms' limits on derivative works and
    redistribution don't name the API, and they exempt "our official API under its terms".
    """

    source = "Jobicy"
    licensed = False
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
    status_days: int | None = None
    API = "https://jobicy.com/api/jobs"
    HOST = "jobicy.com"
    # Each kept posting may be rated, so one search asks for this many.
    COUNT = 50
    # Jobicy's status check takes at most this many IDs a call.
    STATUS_BATCH = 100
    # Jobicy's tag is 2 to 140 characters; commas mean any of them.
    MAX_TAG = 140
    SOURCE = Source("Jobicy", HOST, "remote-jobs")

    def source_at(self, url: str) -> Source | None:
        return None

    def employer_name(self, source: Source) -> str:
        return "Jobicy"

    def credit_url(self, source: Source) -> str:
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

    def postings(self, source: Source, roles: list[str] | None = None) -> list[SourcePosting]:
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
            body = plain_text(str(job.get("jobDescription") or ""))
            lines = [
                title,
                f"Location: {location}",
                f"Type: {kinds}" if kinds else "",
                f"Level: {level}" if level else "",
                _salary(job),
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


class FourDayWeek:
    """Jobs with a 4-day week or shorter hours, through 4dayweek.io's public v2 API.

    Source test, checked 2026-12-03 against the API docs and the API terms. The API is free with no
    key, for job searches that credit 4dayweek.io and link to each job's page on it. The terms ask
    users not to misstate a job's working hours, not to build a competing job board or database,
    to stay within the rate limit (60 requests a minute) and to delete copies within 30 days of
    4dayweek.io revoking access; Delete copies on the Watchlist does that at once.
    """

    source = "4dayweek.io"
    licensed = True
    # A job feed, added to the Watchlist as a whole rather than by a careers URL.
    reads_careers_urls = False
    # v2's name for v1's "posted".
    date_field = "posted_at"
    # At most one pass an hour keeps a search's calls well inside the rate limit.
    poll_interval = timedelta(hours=1)
    # Shown after the employer: "Northwind Labs via 4dayweek.io".
    credit_text = "via 4dayweek.io"
    # The job's page on 4dayweek.io, which the terms ask to link to.
    apply_url_field = "url"
    # A search lists only the newest matches, so a missing job hasn't closed: 4dayweek.io is asked.
    expires_when_missing = False
    API = "https://4dayweek.io/api/v2/jobs"
    HOST = "4dayweek.io"
    SOURCE = Source("4dayweek.io", HOST, "jobs")
    # One call per role, for at most this many roles.
    MAX_ROLES = 5
    # q matches any one word anywhere, so a role's newest matches are read a page of 100 at a
    # time, up to 3 pages, and only titles naming the role are kept. At most 5 roles x 3 pages
    # plus 30 status checks stays inside 60 calls a minute.
    COUNT = 100
    PAGES = 3
    # The newest days asked for, matching the longest Search Window.
    POSTED_DAYS = 15
    # Held postings asked about on one search, one call each, from this many recent days.
    STATUS_LIMIT = 30
    status_days: int | None = 30
    SLUG = re.compile(r"^[a-z0-9-]{1,200}$")
    WORKPLACES = {"onsite": "On-site", "hybrid": "Hybrid", "remote": "Remote"}
    SCHEDULES = {"4_day_week": "4-day week"}

    def source_at(self, url: str) -> Source | None:
        return None

    def employer_name(self, source: Source) -> str:
        return self.source

    def credit_url(self, source: Source) -> str:
        return f"https://{self.HOST}/"

    def _roles(self, roles: list[str]) -> list[str]:
        return [role for role in dict.fromkeys(_one_line(r) for r in roles) if role]

    def note(self, roles: list[str]) -> str | None:
        """Says when only the first roles were searched."""
        wanted = len(self._roles(roles))
        if wanted <= self.MAX_ROLES:
            return None
        return (
            f"4dayweek.io searched the first {self.MAX_ROLES} of your {wanted} roles: it's asked "
            "once per role. Remove some, or put the ones you want most first."
        )

    def _schedule(self, job: dict[str, Any]) -> str:
        """The schedule as 4dayweek.io states it, never more than it says."""
        kind = _one_line(job.get("schedule_type"))
        kind = self.SCHEDULES.get(kind, kind.replace("_", " "))
        hours = [
            f"{value:g}"
            for value in (job.get("hours_per_week_min"), job.get("hours_per_week_max"))
            if isinstance(value, int | float) and value > 0
        ]
        span = f"{'–'.join(hours)} hours a week" if hours else ""
        return ", ".join(part for part in (kind, span) if part)

    def _words(self, text: str) -> set[str]:
        return set(re.findall(r"\w+", text.lower()))

    def _posting(self, job: dict[str, Any], role: str, today: date) -> SourcePosting | None:
        title = _title(job.get("title"))
        slug = str(job.get("slug") or "")
        url = str(job.get(self.apply_url_field) or "")
        if not title or not self.SLUG.match(slug) or urlsplit(url).hostname != self.HOST:
            return None
        # 4dayweek.io's q matches any one word anywhere in a job, so a job is kept only when its
        # title has every word of the role: "Applied AI/ML Engineer" for "Applied AI Engineer".
        if not self._words(role) <= self._words(title):
            return None
        expires = _date(job.get("expires_at"))
        if expires and expires < today:
            return None
        located = [_dict(place) for place in job.get("locations") or []]
        # The primary location first.
        located.sort(key=lambda place: place.get("is_primary") is not True)
        places = _known(
            [_place(p.get("city"), p.get("state"), p.get("country")) for p in located],
            otherwise=["Remote"] if job.get("work_arrangement") == "remote" else [],
        )
        # Pay comes in cents.
        low, high = (
            value / 100 if isinstance(value, int | float) else None
            for value in (job.get("salary_min"), job.get("salary_max"))
        )
        period = PERIODS.get(str(job.get("salary_period") or ""), "")
        # Markdown's heading and bold markers go; the words stay.
        body = re.sub(r"^#{1,6}[ \t]*", "", str(job.get("description") or ""), flags=re.M)
        lines = [
            title,
            _line("Location", "; ".join(places)),
            _line("Workplace", self.WORKPLACES.get(str(job.get("work_arrangement")))),
            _line("Schedule", self._schedule(job)),
            _pay_line(low, high, job.get("salary_currency"), period),
            *filter(None, map(_one_line, body.replace("**", "").splitlines())),
        ]
        text = "\n".join(line for line in lines if line).replace(chr(0), "")
        employer = _title(_dict(job.get("company")).get("name"))
        return SourcePosting(
            external_id=slug,
            title=title,
            location=places[0] if places else "",
            text=text[:MAX_POSTING_LENGTH],
            posted_on=_date(job.get(self.date_field)),
            apply_url=url,
            employer=employer or None,
            credit_url=url,
        )

    def postings(self, source: Source, roles: list[str] | None = None) -> list[SourcePosting]:
        wanted = self._roles(roles or [])[: self.MAX_ROLES]
        if not wanted:
            raise ValueError("4dayweek.io is searched by the roles in your Profile.")
        today = datetime.now(UTC).date()
        found: dict[str, SourcePosting] = {}
        for role in wanted:
            for page in range(1, self.PAGES + 1):
                query = {
                    "q": role,
                    "posted_after": self.POSTED_DAYS,
                    "sort": "date",
                    "limit": self.COUNT,
                    "page": page,
                }
                answer = _dict(fetch_json(f"{self.API}?{urlencode(query)}"))
                for job in answer.get("data") or []:
                    posting = self._posting(_dict(job), role, today)
                    if posting and posting.external_id not in found:
                        found[posting.external_id] = posting
                if answer.get("has_more") is not True:
                    break
        return list(found.values())

    def closed(self, external_ids: list[str]) -> set[str]:
        """The held postings 4dayweek.io no longer lists, asked one by one in the order given.

        Only a "not found" answer or a passed expiry date counts as closed; any other error doesn't.
        """
        today = datetime.now(UTC).date()
        found: set[str] = set()
        for slug in [i for i in external_ids if self.SLUG.match(i)][: self.STATUS_LIMIT]:
            try:
                job = _dict(fetch_json(f"{self.API}/{slug}"))
            except httpx.HTTPStatusError as error:
                if error.response.status_code == 404:
                    found.add(slug)
                continue
            except (httpx.HTTPError, ValueError):
                continue
            expires = _date(job.get("expires_at"))
            if expires and expires < today:
                found.add(slug)
        return found


class Workable(EmployerSource):
    """An employer's Source on Workable, through its public jobs API.

    Source test, checked 2026-12-03 against the public jobs API docs (updated 10 Jun 2025) and the
    Terms of Service (updated 24 Nov 2026). The API needs no key. The Terms are an agreement with
    the employers and users who sign up, and are silent on reading, storing or rating public
    postings. Among signed-up users' duties they bar using "information made available through
    the Services for any purpose" beyond the Agreement, and going past "fair usage limitations";
    those bind the people who signed it, not readers of the jobs widget employers publish through.

    Locations, checked live the same day on Hugging Face (9 jobs), Skroutz (7) and Blueground (3):
    every job had a location, each matching the job's city, and the widget listed the same jobs as
    each careers page. Locations an employer hides stay out, so an office job whose only location
    is hidden has no Location line and Filter treats its office as unknown.
    """

    source = "Workable"
    # The documented www.workable.com/api/accounts endpoint redirects here.
    API_HOST = "apply.workable.com"
    date_field = "published_on"
    # Shown after the employer: "Northwind Labs on Workable job board".
    credit_text = "on Workable job board"
    # The Apply link opens the posting on the employer's own careers page.
    apply_url_field = "url"
    HOSTS = {"apply.workable.com": API_HOST}
    # An older careers page, northwind-labs.workable.com, redirects to apply.workable.com.
    SUBDOMAINS_OF = "workable.com"
    SUBDOMAIN_API_HOST = API_HOST
    RESERVED = frozenset({"www", "apply", "help", "jobs", "resources", "api", "careers", "blog"})

    def _api(self, source: Source) -> str:
        return f"https://{source.api_host}/api/v1/widget/accounts/{source.token}?details=true"

    def employer_name(self, source: Source) -> str:
        return self._named(fetch_json(self._api(source)).get("name"), source)

    def credit_url(self, source: Source) -> str:
        return f"https://apply.workable.com/{source.token}/"

    def postings(self, source: Source, roles: list[str] | None = None) -> list[SourcePosting]:
        listing = fetch_json(self._api(source))
        postings = []
        for job in listing.get("jobs") or []:
            title = _title(job.get("title"))
            if not title or not job.get("shortcode"):
                continue
            remote = job.get("telecommuting") is True
            # The places the careers page shows; a hidden one is the employer's to keep. A job
            # without a locations list has only its one city.
            visible = [
                _place(place.get("city"), place.get("region"), place.get("country"))
                for place in map(_dict, job.get("locations") or [])
                if not place.get("hidden")
            ]
            if not job.get("locations"):
                visible.append(_place(job.get("city"), job.get("state"), job.get("country")))
            places = _known(visible, otherwise=["Remote"] if remote else [])
            postings.append(
                _employer_posting(
                    external_id=str(job["shortcode"]),
                    title=title,
                    places=places,
                    workplace="Remote" if remote else None,
                    kind=_one_line(job.get("employment_type")),
                    salary="",
                    body=[plain_text(str(job.get("description") or ""))],
                    posted_on=_date(job.get(self.date_field)),
                    apply_url=str(job.get(self.apply_url_field) or ""),
                )
            )
        return postings


class Recruitee(EmployerSource):
    """An employer's Source on Recruitee, through its public Careers Site API.

    Source test, checked 2026-12-03 against the Careers Site API docs (updated 9 Jun 2025) and the
    Tellent Terms and Conditions (modified 15 Jun 2026). The API needs no key, and the Terms are
    an agreement with subscribing employers that is silent on reading, storing or rating public
    postings.
    """

    source = "Recruitee"
    date_field = "published_at"
    # Shown after the employer: "Northwind Labs on Recruitee job board".
    credit_text = "on Recruitee job board"
    # The Apply link opens the posting on the employer's careers site.
    apply_url_field = "careers_url"
    # Every employer's careers site is its own subdomain: northwind-labs.recruitee.com.
    SUBDOMAINS_OF = "recruitee.com"
    SUBDOMAIN_API_HOST = "{token}.recruitee.com"
    RESERVED = frozenset({"www", "app", "api", "docs", "support", "blog", "help"})
    # Employment type code words; others, like "permanent", read as they are.
    WORDS = {
        "fulltime": "Full-time",
        "parttime": "Part-time",
        "fixed-term": "fixed term",
        "freelance": "Freelance",
        "internship": "Internship",
        "traineeship": "Traineeship",
        "volunteer": "Volunteer",
        "temporary": "Temporary",
    }
    # The first flag set wins, should an offer set more than one.
    WORKPLACES = {"remote": "Remote", "hybrid": "Hybrid", "on_site": "On-site"}

    def _api(self, source: Source) -> str:
        return f"https://{source.token}.recruitee.com/api/offers/"

    def employer_name(self, source: Source) -> str:
        offers = fetch_json(self._api(source)).get("offers") or []
        return self._named(_dict(offers[0]).get("company_name") if offers else "", source)

    def credit_url(self, source: Source) -> str:
        return f"https://{source.token}.recruitee.com/"

    def _kind(self, code: Any) -> str:
        """An employment type code in words: "fulltime_permanent" -> "Full-time, permanent"."""
        code = _one_line(code).replace("fixed_term", "fixed-term")
        text = ", ".join(self.WORDS.get(word, word) for word in code.split("_") if word)
        return text[:1].upper() + text[1:]

    def postings(self, source: Source, roles: list[str] | None = None) -> list[SourcePosting]:
        listing = fetch_json(self._api(source))
        postings = []
        for offer in listing.get("offers") or []:
            title = _title(offer.get("title"))
            if (
                not title
                or offer.get("id") is None
                or offer.get("status", "published") != "published"
            ):
                continue
            # Each place's city, state and country, or its own name when those are empty; the
            # offer's one location when it lists none.
            places = _known(
                [
                    _place(place.get("city"), place.get("state"), place.get("country"))
                    or _one_line(place.get("name"))
                    for place in map(_dict, offer.get("locations") or [])
                ],
                otherwise=_known([_one_line(offer.get("location"))]),
            )
            flags = [label for flag, label in self.WORKPLACES.items() if offer.get(flag) is True]
            pay = _dict(offer.get("salary"))
            postings.append(
                _employer_posting(
                    external_id=str(offer["id"]),
                    title=title,
                    places=places,
                    workplace=flags[0] if flags else None,
                    kind=self._kind(offer.get("employment_type_code")),
                    salary=_pay_line(
                        _number(pay.get("min")),
                        _number(pay.get("max")),
                        pay.get("currency"),
                        PERIODS.get(str(pay.get("period")), ""),
                    ),
                    body=[
                        plain_text(str(offer.get("description") or "")),
                        plain_text(str(offer.get("requirements") or "")),
                    ],
                    # Recruitee writes dates as "2026-11-27 15:40:24 UTC".
                    posted_on=_date(str(offer.get(self.date_field) or "")[:10] or None),
                    apply_url=str(offer.get(self.apply_url_field) or ""),
                )
            )
        return postings


def _title(value: Any) -> str:
    """A title or name, with control characters removed, at most MAX_TITLE_LENGTH long."""
    return strip_controls(str(value or ""))[:MAX_TITLE_LENGTH].strip()


def _known(places: list[str], otherwise: list[str] | None = None) -> list[str]:
    """The places that are filled in, each once, or `otherwise` when none are."""
    return [place for place in dict.fromkeys(places) if place] or (otherwise or [])


def _place(city: Any, region: Any, country: Any) -> str:
    """A place as "City, Region, Country", leaving out empty or repeated parts."""
    return ", ".join(
        part for part in dict.fromkeys(map(_one_line, (city, region, country))) if part
    )


def _number(value: Any) -> float | None:
    """A pay bound a Source may send as text."""
    try:
        return float(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


Adapter = Greenhouse | Ashby | Lever | Workable | Recruitee | Jobicy | FourDayWeek
GREENHOUSE = Greenhouse()
ASHBY = Ashby()
LEVER = Lever()
WORKABLE = Workable()
RECRUITEE = Recruitee()
JOBICY = Jobicy()
FOURDAYWEEK = FourDayWeek()
ADAPTERS: dict[str, Adapter] = {
    adapter.source: adapter
    for adapter in (GREENHOUSE, ASHBY, LEVER, WORKABLE, RECRUITEE, JOBICY, FOURDAYWEEK)
}


def adapter_for(name: str) -> Adapter:
    """The adapter that reads a Source, by the name its Watchlist entry and postings store."""
    return ADAPTERS[name]


# Sources whose terms ask for copies to be deleted if they withdraw access.
LICENSED = {adapter.source for adapter in ADAPTERS.values() if adapter.licensed}


def find_source(url: str) -> Source | None:
    for adapter in ADAPTERS.values():
        source = adapter.source_at(url)
        if source:
            return source
    return None

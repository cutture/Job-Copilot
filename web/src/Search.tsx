import { useEffect, useId, useRef, useState } from "react";
import type { FormEvent } from "react";
import { load, send } from "./api";
import { usePolling } from "./usePolling";
import type { ApiPath } from "./api";
import { ConfirmDelete } from "./ConfirmDelete";

type WatchlistEntry = { id: string; name: string; source: string; failure: string | null };
type SearchStatus = { runs_left: number; daily_limit: number; searching: boolean };

// Job feeds are added whole, then searched by the Profile's roles.
const FEEDS = [
  { slug: "jobicy", source: "Jobicy", about: "remote jobs from many employers" },
  { slug: "4dayweek", source: "4dayweek.io", about: "jobs with a 4-day week or shorter hours" },
];
// A Source whose licence may be withdrawn, so its copies can all be deleted at once.
const LICENSED = "4dayweek.io";

// Refreshes load several things at once, so a failed one rejects the whole refresh.
async function getJson<T>(path: ApiPath): Promise<T> {
  const result = await load<T>(path, "We couldn't refresh Search. Try refreshing the page.");
  if (!result.ok) throw new Error(result.message);
  return result.data;
}

// The search's state and actions, shared by the header's Search now and the Watchlist card.
// onSearching: whether a search is running, so the dashboard polls the Job Postings list while it does.
// active: whether Job Postings is open; off it, nothing is read or polled, and it starts afresh on return.
export function useSearch(onProgress: () => void, onSearching: (searching: boolean) => void, active = true) {
  const [status, setStatus] = useState<SearchStatus | null>(null);
  const [watchlist, setWatchlist] = useState<WatchlistEntry[]>([]);
  const [adding, setAdding] = useState(false);
  const [url, setUrl] = useState("");
  const [message, setMessage] = useState("");
  const [removing, setRemoving] = useState<WatchlistEntry | null>(null);
  const [alsoDelete, setAlsoDelete] = useState(false);
  // How many of the licensed Source's postings still hold its text.
  const [copies, setCopies] = useState(0);

  // Whether Job Postings is open; a reply arriving after leaving it is dropped.
  const open = useRef(active);

  async function refresh() {
    const [nextStatus, entries] = await Promise.all([
      getJson<SearchStatus>("/api/search"),
      getJson<WatchlistEntry[]>("/api/watchlist"),
    ]);
    if (!open.current) return nextStatus;
    setStatus(nextStatus);
    setWatchlist(entries);
    getJson<{ copies: number }>(`/api/job-postings/from/${encodeURIComponent(LICENSED)}`)
      .then((found) => setCopies(found.copies))
      .catch(() => setCopies(0));
    return nextStatus;
  }

  useEffect(() => {
    open.current = active;
    if (!active) return;
    refresh().catch(() => setMessage("We couldn't load your Watchlist. Try refreshing the page."));
    // Off this screen, no search keeps the list polling.
    return () => {
      open.current = false;
      onSearching(false);
      setStatus(null);
      setWatchlist([]);
      setCopies(0);
      setMessage("");
      setAdding(false);
      setUrl("");
      setRemoving(null);
      setAlsoDelete(false);
    };
  }, [active]);

  const searching = status?.searching ?? false;
  // Search's own status and Watchlist; the dashboard polls the Job Postings list, once a tick.
  usePolling(active && searching, refresh);
  useEffect(() => {
    if (active) onSearching(searching);
  }, [active, searching, onSearching]);

  async function searchNow() {
    setMessage("");
    const result = await send<SearchStatus>("POST", "/api/search", undefined, "We couldn't start a search. Try again in a minute.");
    if (!result.ok) {
      setMessage(result.message);
      return;
    }
    setStatus(result.data);
  }

  async function addEmployer(event: FormEvent) {
    event.preventDefault();
    setMessage("");
    const result = await send("POST", "/api/watchlist", { url }, "We couldn't add this employer. Try again.");
    if (!result.ok) {
      setMessage(result.message);
      return;
    }
    setUrl("");
    await refresh().catch(() => {});
  }

  async function addFeed(feed: (typeof FEEDS)[number]) {
    setMessage("");
    const result = await send("POST", `/api/watchlist/feeds/${feed.slug}`, undefined, `We couldn't add ${feed.source}. Try again.`);
    if (!result.ok) {
      setMessage(result.message);
      return;
    }
    await refresh().catch(() => {});
  }

  async function deleteCopies(source: string): Promise<boolean> {
    const result = await send<{ deleted: number; kept_for_applications: number }>(
      "DELETE",
      `/api/job-postings/from/${encodeURIComponent(source)}`,
      undefined,
      `We couldn't delete ${source}'s Job Postings. Try again.`,
    );
    if (!result.ok) {
      setMessage(result.message);
      return false;
    }
    const { deleted, kept_for_applications: kept } = result.data;
    setMessage(
      `Deleted ${deleted} ${source} Job Postings.` +
        (kept ? ` ${kept} with an Application keep only their title, employer and link.` : ""),
    );
    setCopies(0);
    onProgress();
    return true;
  }

  async function removeEntry(entry: WatchlistEntry, withCopies = false) {
    setRemoving(null);
    // Copies go first, so if that fails the entry stays and removing it can be tried again.
    if (withCopies && !(await deleteCopies(entry.source))) return;
    const result = await send("DELETE", `/api/watchlist/${entry.id}`, undefined, `We couldn't remove ${entry.name}. Try again.`);
    if (!result.ok) {
      setMessage(result.message);
      return;
    }
    await refresh().catch(() => {});
  }

  return {
    status,
    watchlist,
    searching,
    adding,
    setAdding,
    url,
    setUrl,
    message,
    removing,
    setRemoving,
    alsoDelete,
    setAlsoDelete,
    copies,
    searchNow,
    addEmployer,
    addFeed,
    deleteCopies,
    removeEntry,
  };
}

type Search = ReturnType<typeof useSearch>;
const canSearch = (search: Search) => !search.searching && search.status?.runs_left !== 0;

// The header's button, with today's runs left, which describe it rather than join its name.
export function SearchNow({ search }: { search: Search }) {
  const { status, searching } = search;
  const runsLeft = useId();
  return (
    <>
    <button
      className="btn btn-primary"
      onClick={search.searchNow}
      disabled={!canSearch(search)}
      aria-describedby={status ? runsLeft : undefined}
    >
      {searching ? "Searching…" : "Search now"}
      {status && (
        <span className="mono" aria-hidden="true">
          {" "}· {status.runs_left}/{status.daily_limit}
        </span>
      )}
    </button>
    {status && (
      <span id={runsLeft} hidden>
        {status.runs_left} of {status.daily_limit} runs left today
      </span>
    )}
    </>
  );
}

// The search's notices and the first-run card, across the screen. firstRun: the person has no
// Job Postings at all yet.
export function SearchNotices({ search, firstRun = false }: { search: Search; firstRun?: boolean }) {
  const { status, searching, adding, setAdding } = search;
  return (
    <>
      {searching && (
        <p role="status" className="banner banner-info">
          Searching your Watchlist. New Matches appear as they're rated.
        </p>
      )}
      {status && !searching && status.runs_left === 0 && (
        <p className="banner banner-warning">
          Today's {status.daily_limit} searches are used. Search is available again tomorrow.
        </p>
      )}
      {firstRun && !adding && (
        <div className="card first-run">
          <h2>No Job Postings yet</h2>
          <p className="muted">Add employers you like, then search. We'll rate every Match against your Evidence.</p>
          <div className="row">
            <button className="btn btn-primary" onClick={search.searchNow} disabled={!canSearch(search)}>
              Search now
            </button>
            <button className="btn" onClick={() => setAdding(true)}>
              Add a job source
            </button>
          </div>
        </div>
      )}
    </>
  );
}

// The Watchlist card: its Sources, adding and removing them, and each one's failure.
export function Watchlist({ search }: { search: Search }) {
  const { status, watchlist, searching, adding, setAdding, url, setUrl, message, removing, copies } = search;
  const failures = watchlist.filter((entry) => entry.failure);
  const unwatchedFeeds = FEEDS.filter((feed) => !watchlist.some((entry) => entry.source === feed.source));
  return (
    <section aria-label="Watchlist" className="card">
        <div className="card-head">
          <h2>Watchlist</h2>
          {searching && <span className="pill pill-cyan">Searching…</span>}
        </div>
        <div className="chips">
          {watchlist.map((entry) => (
            <span key={entry.id} className="chip">
              {entry.name === entry.source ? entry.name : `${entry.name} (${entry.source})`}
              <button
                className="chip-remove"
                aria-label={`Remove ${entry.name}`}
                onClick={() => {
                  if (entry.source === LICENSED) {
                    search.setAlsoDelete(false);
                    search.setRemoving(entry);
                  } else void search.removeEntry(entry);
                }}
              >
                ×
              </button>
            </span>
          ))}
          {status &&
            unwatchedFeeds.map((feed) => (
              <button
                key={feed.slug}
                className="chip chip-add"
                aria-label={`Add ${feed.source}`}
                onClick={() => search.addFeed(feed)}
              >
                + {feed.source}
              </button>
            ))}
          <button className="chip chip-add" aria-expanded={adding} onClick={() => setAdding(!adding)}>
            + Careers page
          </button>
        </div>
        {status && unwatchedFeeds.length > 0 && (
          <p className="small muted feeds">
            {unwatchedFeeds.map((feed) => (
              <span key={feed.slug}>{`${feed.source}: ${feed.about}`}</span>
            ))}
          </p>
        )}
        {adding && (
          <form onSubmit={search.addEmployer} className="row careers-form">
            <label htmlFor="careers-url" className="field-label">
              Add employer by careers page URL
            </label>
            <input
              id="careers-url"
              className="input"
              value={url}
              onChange={(event) => setUrl(event.target.value)}
              required
            />
            <button type="submit" className="btn btn-primary" disabled={!url.trim()}>
              Add to Watchlist
            </button>
          </form>
        )}
        {removing && (
          <div role="group" aria-label={`Remove ${removing.name}?`} className="confirm-box">
            Remove {removing.name} from your Watchlist?
            <label className="check">
              <input
                type="checkbox"
                checked={search.alsoDelete}
                onChange={(event) => search.setAlsoDelete(event.target.checked)}
              />
              Also delete its Job Postings (do this if {removing.name} withdraws its licence)
            </label>
            <button className="btn btn-danger btn-small" onClick={() => search.removeEntry(removing, search.alsoDelete)}>
              Remove
            </button>
            <button className="btn btn-small" onClick={() => search.setRemoving(null)}>
              Cancel
            </button>
          </div>
        )}
        {failures.map((entry) => (
          <p key={entry.id} className="source-failure">
            {entry.failure}
          </p>
        ))}
        {message && (
          <p role="alert" className="small">
            {message}
          </p>
        )}
        {copies > 0 && !watchlist.some((entry) => entry.source === LICENSED) && (
          <div className="danger-row">
            <ConfirmDelete
              label={`Delete ${LICENSED} copies`}
              question={`Delete every ${LICENSED} Job Posting and its Match? Ones with an Application keep only their title, employer and link.`}
              onConfirm={() => search.deleteCopies(LICENSED)}
            />
          </div>
        )}
    </section>
  );
}

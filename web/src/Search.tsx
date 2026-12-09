import { useEffect, useState } from "react";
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

// firstRun: the person has no Job Postings at all yet. onSearching: whether a search is running,
// so the dashboard polls the Job Postings list while it does.
export function Search({
  onProgress,
  onSearching,
  firstRun = false,
}: {
  onProgress: () => void;
  onSearching: (searching: boolean) => void;
  firstRun?: boolean;
}) {
  const [status, setStatus] = useState<SearchStatus | null>(null);
  const [watchlist, setWatchlist] = useState<WatchlistEntry[]>([]);
  const [adding, setAdding] = useState(false);
  const [url, setUrl] = useState("");
  const [message, setMessage] = useState("");
  const [removing, setRemoving] = useState<WatchlistEntry | null>(null);
  const [alsoDelete, setAlsoDelete] = useState(false);
  // How many of the licensed Source's postings still hold its text.
  const [copies, setCopies] = useState(0);

  async function refresh() {
    const [nextStatus, entries] = await Promise.all([
      getJson<SearchStatus>("/api/search"),
      getJson<WatchlistEntry[]>("/api/watchlist"),
    ]);
    setStatus(nextStatus);
    setWatchlist(entries);
    getJson<{ copies: number }>(`/api/job-postings/from/${encodeURIComponent(LICENSED)}`)
      .then((found) => setCopies(found.copies))
      .catch(() => setCopies(0));
    return nextStatus;
  }

  useEffect(() => {
    refresh().catch(() => setMessage("We couldn't load your Watchlist. Try refreshing the page."));
  }, []);

  const searching = status?.searching ?? false;
  // Search's own status and Watchlist; the dashboard polls the Job Postings list, once a tick.
  usePolling(searching, refresh);
  useEffect(() => onSearching(searching), [searching, onSearching]);
  // Off this screen, no search keeps the list polling.
  useEffect(() => () => onSearching(false), [onSearching]);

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

  const failures = watchlist.filter((entry) => entry.failure);
  const unwatchedFeeds = FEEDS.filter((feed) => !watchlist.some((entry) => entry.source === feed.source));
  return (
    <section style={{ border: "1px solid #ccc", borderRadius: 8, padding: 12, marginBottom: 12 }}>
      <button onClick={searchNow} disabled={searching || status?.runs_left === 0}>
        {searching ? "Searching…" : "Search now"}
      </button>{" "}
      {status && (
        <span style={{ fontSize: 13 }}>
          {status.runs_left} of {status.daily_limit} runs left today
        </span>
      )}{" "}
      <button aria-expanded={adding} onClick={() => setAdding(!adding)}>
        Add a job source
      </button>
      {searching && <p style={{ margin: "6px 0 0" }}>Searching your Watchlist. New Matches appear as they're rated.</p>}
      {status && !searching && status.runs_left === 0 && (
        <p style={{ margin: "6px 0 0", background: "#fff8e1", padding: "4px 8px" }}>
          Today's {status.daily_limit} searches are used. Search is available again tomorrow.
        </p>
      )}
      {adding && (
        <form onSubmit={addEmployer} style={{ marginTop: 8 }}>
          <label htmlFor="careers-url">Add employer by careers page URL</label>{" "}
          <input id="careers-url" size={40} value={url} onChange={(event) => setUrl(event.target.value)} required />{" "}
          <button type="submit" disabled={!url.trim()}>
            Add to Watchlist
          </button>
        </form>
      )}
      {status && unwatchedFeeds.length > 0 && (
        <p style={{ margin: "8px 0 0", fontSize: 13 }}>
          Job feeds:{" "}
          {unwatchedFeeds.map((feed) => (
            <span key={feed.slug} style={{ marginRight: 8 }}>
              {feed.source}: {feed.about} <button onClick={() => addFeed(feed)}>Add {feed.source}</button>
            </span>
          ))}
        </p>
      )}
      {message && <p role="alert">{message}</p>}
      {firstRun && !adding && (
        <div style={{ border: "1px solid #ddd", borderRadius: 8, padding: "8px 12px", marginTop: 8 }}>
          <h3 style={{ marginTop: 0 }}>No Job Postings yet</h3>
          <p>Add employers you like, then search. We'll rate every Match against your Evidence.</p>
          <button onClick={searchNow} disabled={searching || status?.runs_left === 0}>
            Search now
          </button>{" "}
          <button onClick={() => setAdding(true)}>Add a job source</button>
        </div>
      )}
      {failures.map((entry) => (
        <p key={entry.id} style={{ background: "#fff8e1", padding: "4px 8px" }}>
          {entry.failure}
        </p>
      ))}
      {watchlist.length > 0 && (
        <div style={{ fontSize: 13, marginTop: 8 }}>
          Watchlist:{" "}
          {watchlist.map((entry) => (
            <span key={entry.id} style={{ marginRight: 8 }}>
              {entry.name === entry.source ? entry.name : `${entry.name} (${entry.source})`}{" "}
              <button
                aria-label={`Remove ${entry.name}`}
                onClick={() => {
                  if (entry.source === LICENSED) {
                    setAlsoDelete(false);
                    setRemoving(entry);
                  } else void removeEntry(entry);
                }}
              >
                ×
              </button>
            </span>
          ))}
        </div>
      )}
      {removing && (
        <div role="group" aria-label={`Remove ${removing.name}?`} style={{ fontSize: 13, marginTop: 4 }}>
          Remove {removing.name} from your Watchlist?{" "}
          <label>
            <input type="checkbox" checked={alsoDelete} onChange={(event) => setAlsoDelete(event.target.checked)} />
            Also delete its Job Postings (do this if {removing.name} withdraws its licence)
          </label>{" "}
          <button onClick={() => removeEntry(removing, alsoDelete)}>Remove</button>{" "}
          <button onClick={() => setRemoving(null)}>Cancel</button>
        </div>
      )}
      {copies > 0 && !watchlist.some((entry) => entry.source === LICENSED) && (
        <p style={{ margin: "4px 0 0", fontSize: 13 }}>
          <ConfirmDelete
            label={`Delete ${LICENSED} copies`}
            question={`Delete every ${LICENSED} Job Posting and its Match? Ones with an Application keep only their title, employer and link.`}
            onConfirm={() => deleteCopies(LICENSED)}
          />
        </p>
      )}
    </section>
  );
}

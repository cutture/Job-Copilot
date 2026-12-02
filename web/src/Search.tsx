import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { ConfirmDelete } from "./ConfirmDelete";

type WatchlistEntry = { id: string; name: string; source: string; failure: string | null };
type SearchStatus = { runs_left: number; daily_limit: number; searching: boolean };

const REFRESH_MS = 2000;
// Job feeds are added whole, then searched by the Profile's roles.
const FEEDS = [
  { slug: "jobicy", source: "Jobicy", about: "remote jobs from many employers" },
  { slug: "4dayweek", source: "4dayweek.io", about: "jobs with a 4-day week or shorter hours" },
];
// A Source whose licence may be withdrawn, so its copies can all be deleted at once.
const LICENSED = "4dayweek.io";

async function getJson<T>(url: string): Promise<T> {
  const response = await fetch(url);
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.json();
}

async function detail(response: Response, fallback: string): Promise<string> {
  try {
    const body = await response.json();
    return typeof body.detail === "string" ? body.detail : fallback;
  } catch {
    return fallback;
  }
}

// firstRun: the person has no Job Postings at all yet.
export function Search({ onProgress, firstRun = false }: { onProgress: () => void; firstRun?: boolean }) {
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
  useEffect(() => {
    if (!searching) return;
    // New postings appear while the search runs; a failed refresh tries again on the next tick.
    const timer = setInterval(() => {
      refresh()
        .then(onProgress)
        .catch(() => {});
    }, REFRESH_MS);
    return () => clearInterval(timer);
  }, [searching, onProgress]);

  async function searchNow() {
    setMessage("");
    const response = await fetch("/api/search", { method: "POST" }).catch(() => null);
    if (!response?.ok) {
      setMessage(response ? await detail(response, "We couldn't start a search.") : "We couldn't start a search.");
      return;
    }
    setStatus(await response.json());
  }

  async function addEmployer(event: FormEvent) {
    event.preventDefault();
    setMessage("");
    const response = await fetch("/api/watchlist", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url }),
    }).catch(() => null);
    if (!response?.ok) {
      setMessage(response ? await detail(response, "We couldn't add this employer.") : "We couldn't add this employer.");
      return;
    }
    setUrl("");
    await refresh().catch(() => {});
  }

  async function addFeed(feed: (typeof FEEDS)[number]) {
    setMessage("");
    const response = await fetch(`/api/watchlist/feeds/${feed.slug}`, { method: "POST" }).catch(() => null);
    if (!response?.ok) {
      const fallback = `We couldn't add ${feed.source}.`;
      setMessage(response ? await detail(response, fallback) : fallback);
      return;
    }
    await refresh().catch(() => {});
  }

  async function deleteCopies(source: string): Promise<boolean> {
    const response = await fetch(`/api/job-postings/from/${encodeURIComponent(source)}`, {
      method: "DELETE",
    }).catch(() => null);
    if (!response?.ok) {
      setMessage(`We couldn't delete ${source}'s Job Postings. Try again.`);
      return false;
    }
    const { deleted, kept_for_applications: kept } = await response.json();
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
    const response = await fetch(`/api/watchlist/${entry.id}`, { method: "DELETE" }).catch(() => null);
    if (!response?.ok) {
      setMessage(`We couldn't remove ${entry.name}. Try again.`);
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

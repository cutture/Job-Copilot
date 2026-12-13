import { useCallback, useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import { load, send } from "./api";
import { usePolling } from "./usePolling";
import { Application } from "./Application";
import { Applications } from "./Applications";
import { EvalRuns } from "./EvalRuns";
import { CheckIns, Funnel } from "./Funnel";
import { ConfirmDelete } from "./ConfirmDelete";
import { deletionNotice } from "./labels";
import { Matches, Origin, deleteQuestion } from "./Matches";
import type { Match, PostingOrigin, RatedPosting, RatingState } from "./Matches";
import { Profile } from "./Profile";
import { SearchNotices, SearchNow, Watchlist, useSearch } from "./Search";
import { ModelSettings } from "./ModelSettings";
import { CheckInEmailSettings } from "./CheckInEmail";
import { StepModels } from "./Recommendations";
import { Spending } from "./Spending";
import { Frame } from "./Frame";
import type { View } from "./Frame";

type JobPosting = PostingOrigin & {
  id: string;
  title: string;
  status: string;
  posting_type: "employment" | "freelance" | null;
  filter_reason: string | null;
  // When a Filtered Posting is deleted.
  deletes_on?: string | null;
  salary_note: string | null;
  rating_state?: RatingState | null;
  match?: Match | null;
  application_id?: string | null;
  // A Rescore of its Match is queued or running.
  rescoring?: boolean;
};

// A model step paused after its models kept failing; its work waits until it tries again.
// It checks again whenever the postings refresh, so a Retry or the pause ending clears it.
function PausedSteps({ refreshOn }: { refreshOn: unknown }) {
  type PausedStep = { label: string; until: string; can_retry: boolean };
  const [paused, setPaused] = useState<PausedStep[]>([]);
  useEffect(() => {
    // Quiet when it can't be checked: the banner is only a hint.
    load<PausedStep[]>("/api/paused-steps", "We couldn't check for paused steps.").then((result) => {
      if (result.ok) setPaused(Array.isArray(result.data) ? result.data : []);
      else if (result.status !== null) setPaused([]);
    });
  }, [refreshOn]);
  return (
    <>
      {paused.map((step) => (
        <p key={step.label} role="status" className="banner banner-alert">
          <b>{step.label} is paused because its models kept failing.</b> Its work waits, so nothing is spent on
          calls that would fail. It tries again at {new Date(step.until).toLocaleTimeString()}
          {step.can_retry ? ", or use Retry to try now" : ""}. Everything else still works.
        </p>
      ))}
    </>
  );
}

function PostingRow({
  posting,
  onDelete,
  onRetry,
}: {
  posting: JobPosting;
  onDelete: (posting: JobPosting) => void;
  onRetry?: (posting: JobPosting) => void;
}) {
  const notice = deletionNotice(
    posting.deletes_on,
    "This posting",
    ". Filtered Postings are kept 30 days, so there's nothing to do.",
  );
  return (
    <li className="posting-row">
      <div>
        <b>{posting.title}</b>
        <div className="small muted">
          <Origin posting={posting} />
          {posting.posting_type && (
            <>
              {" · "}
              <span>{posting.posting_type === "freelance" ? "Freelance" : "Employment"}</span>
            </>
          )}
          {posting.salary_note && (
            <>
              {" · "}
              <em>{posting.salary_note}</em>
            </>
          )}
        </div>
        {posting.status === "queued" && <em className="small">Working on the title…</em>}
        {posting.status === "model_unavailable" && (
          <em className="small">Our AI model couldn't read this posting. We'll try again on your next search.</em>
        )}
        {posting.status === "not_rated" && (
          <>
            <em className="small">Our AI model couldn't rate this posting.</em>{" "}
            {onRetry && (
              <button className="btn btn-small" onClick={() => onRetry(posting)}>
                Retry
              </button>
            )}
          </>
        )}
        {posting.rating_state === "rating" && <em className="small">Rating…</em>}
        {posting.filter_reason && <div className="small">{posting.filter_reason}</div>}
        {notice && <div className="small muted">{notice}</div>}
      </div>
      <ConfirmDelete question={deleteQuestion(posting)} onConfirm={() => onDelete(posting)} />
    </li>
  );
}

// The foot of the Matches card: postings not rated yet, open so one just pasted stays in view,
// with the count still waiting; then the Filtered Postings, folded up until asked for.
function PendingPostings({
  notRated,
  waiting,
  filtered,
  showFiltered,
  onShowFiltered,
  onDelete,
  onRetry,
}: {
  notRated: JobPosting[];
  waiting: number;
  filtered: JobPosting[];
  showFiltered: boolean;
  onShowFiltered: (show: boolean) => void;
  onDelete: (posting: JobPosting) => void;
  onRetry: (posting: JobPosting) => void;
}) {
  const [showNotRated, setShowNotRated] = useState(true);
  return (
    <>
      {(notRated.length > 0 || waiting > 0) && (
        <div className="pending">
          <button
            className="btn btn-small btn-ghost"
            aria-expanded={showNotRated}
            onClick={() => setShowNotRated(!showNotRated)}
          >
            {showNotRated ? "Hide" : "Show"} {notRated.length + waiting} not rated yet
          </button>
          {showNotRated && (
            <>
              {waiting > 0 && (
                <p className="small muted">
                  {waiting} {waiting === 1 ? "posting" : "postings"} waiting to be rated
                </p>
              )}
              <ul className="posting-rows">
                {notRated.map((posting) => (
                  <PostingRow key={posting.id} posting={posting} onDelete={onDelete} onRetry={onRetry} />
                ))}
              </ul>
            </>
          )}
        </div>
      )}
      {filtered.length > 0 && (
        <div className="pending">
          <button
            className="btn btn-small btn-ghost"
            aria-expanded={showFiltered}
            onClick={() => onShowFiltered(!showFiltered)}
          >
            {showFiltered ? "Hide" : "Show"} {filtered.length} Filtered {filtered.length === 1 ? "Posting" : "Postings"}
          </button>
          {showFiltered && (
            <ul className="posting-rows">
              {filtered.map((posting) => (
                <PostingRow key={posting.id} posting={posting} onDelete={onDelete} />
              ))}
            </ul>
          )}
        </div>
      )}
    </>
  );
}

const loadPostings = () =>
  load<JobPosting[]>("/api/job-postings", "We couldn't load your Job Postings. Try refreshing the page.");

// The screens whose header carries actions of their own, so the frame leaves it to them.
const OWN_HEADERS: View[] = ["applications", "profile", "evals"];

export function App() {
  const [postings, setPostings] = useState<JobPosting[] | null>(null);
  const [text, setText] = useState("");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const [view, setView] = useState<View>("postings");
  const [profileName, setProfileName] = useState<string | null>(null);
  const [showFiltered, setShowFiltered] = useState(false);
  const [evidenceDraft, setEvidenceDraft] = useState("");
  const [applicationId, setApplicationId] = useState<string | null>(null);

  useEffect(() => {
    loadPostings().then((result) => (result.ok ? setPostings(result.data) : setError(result.message)));
  }, []);

  // The avatar's initials; read again on each page change, so a name saved on the Profile shows.
  useEffect(() => {
    load<{ name?: unknown }>("/api/profile", "We couldn't load your Profile.").then((result) => {
      if (result.ok) setProfileName(typeof result.data?.name === "string" ? result.data.name : null);
    });
  }, [view, applicationId]);

  function navigate(next: View) {
    setApplicationId(null);
    if (next === "profile") setEvidenceDraft("");
    setView(next);
  }

  // A search adds postings as it runs; a failed refresh just waits for the next one.
  const refreshPostings = useCallback(
    () =>
      loadPostings().then((result) => {
        if (result.ok) setPostings(result.data);
      }),
    [],
  );

  const processing =
    postings?.some(
      (posting) => posting.status === "queued" || posting.rating_state === "rating" || posting.rescoring,
    ) ?? false;
  const rated = postings?.filter((posting): posting is RatedPosting & JobPosting => !!posting.match) ?? [];
  const waiting = postings?.filter((posting) => posting.rating_state === "waiting").length ?? 0;
  const shown =
    postings?.filter(
      (posting) => posting.status !== "filtered" && !posting.match && posting.rating_state !== "waiting",
    ) ?? [];
  const filtered = postings?.filter((posting) => posting.status === "filtered") ?? [];
  // A search found postings, but the Filter set every one aside.
  const noMatchesThisTime = !!postings?.length && !rated.length && !shown.length && !waiting && filtered.length > 0;
  // Open Matches whose rating relied on Evidence that's since been deleted.
  const profileChanged = rated.filter((posting) => posting.match.profile_changed && !posting.application_id).length;

  // A search saves each Source's postings as it goes, so the list is polled while it runs, and
  // read once more as it ends: one poller, so a tick fetches the list once.
  const [searching, setSearching] = useState(false);
  const wasSearching = useRef(false);
  useEffect(() => {
    if (wasSearching.current && !searching) refreshPostings();
    wasSearching.current = searching;
  }, [searching, refreshPostings]);
  usePolling(processing || searching, refreshPostings);
  // Job Postings' search, shared by the header's Search now and the Watchlist card.
  const onPostings = view === "postings" && !applicationId;
  const search = useSearch(refreshPostings, setSearching, onPostings);
  const [pasting, setPasting] = useState(false);
  useEffect(() => {
    if (!onPostings) setPasting(false);
  }, [onPostings]);

  async function addPosting(event: FormEvent) {
    event.preventDefault();
    setSaving(true);
    setError("");
    const saved = await send(
      "POST",
      "/api/job-postings",
      { text },
      "We couldn't save this posting. Your text is still here, so try again.",
    );
    if (!saved.ok) {
      setError(saved.message);
      setSaving(false);
      return;
    }
    setText("");
    const loaded = await loadPostings();
    if (loaded.ok) setPostings(loaded.data);
    else setError("Your posting was saved, but we couldn't refresh the list. Try refreshing the page.");
    setSaving(false);
  }

  async function applyTo(posting: RatedPosting) {
    if (posting.application_id) {
      setApplicationId(posting.application_id);
      return;
    }
    setError("");
    const result = await send<{ id: string }>(
      "POST",
      "/api/applications",
      { job_posting_id: posting.id },
      "We couldn't start this Application. Try again.",
    );
    if (!result.ok) {
      setError(result.message);
      return;
    }
    setApplicationId(result.data.id);
  }

  async function deletePosting(posting: { id: string }) {
    setError("");
    const result = await send("DELETE", `/api/job-postings/${posting.id}`, undefined, "We couldn't delete this Job Posting. Try again.");
    if (!result.ok) {
      setError(result.message);
      return;
    }
    refreshPostings();
  }

  async function retryRating(posting: { id: string }) {
    setError("");
    const result = await send(
      "POST",
      `/api/job-postings/${posting.id}/retry-rating`,
      undefined,
      "We couldn't retry rating this Job Posting. Try again.",
    );
    if (!result.ok) {
      setError(result.message);
      return;
    }
    refreshPostings();
  }

  function backToListings() {
    setApplicationId(null);
    setView("postings");
    refreshPostings();
  }

  if (applicationId) {
    return (
      <Frame view={view} name={profileName} onNavigate={navigate} header={false}>
        <Application
          id={applicationId}
          onBack={backToListings}
          onOpenSettings={() => {
            setApplicationId(null);
            setView("spending");
          }}
          onAddToProfile={(draft) => {
            setApplicationId(null);
            setEvidenceDraft(draft);
            setView("profile");
          }}
        />
      </Frame>
    );
  }

  if (view === "postings")
    return (
      <Frame
        view={view}
        name={profileName}
        onNavigate={navigate}
        actions={
          <>
            <CheckIns />
            <button className="btn" aria-expanded={pasting} onClick={() => setPasting(!pasting)}>
              Paste a Job Posting
            </button>
            <SearchNow search={search} />
          </>
        }
      >
        <div className="stack postings">
          {pasting && (
            <form onSubmit={addPosting} className="card paste-card">
              <label htmlFor="posting" className="field-label">
                Paste a Job Posting
              </label>
              <p id="posting-notice" className="small muted">
                Paste only from an employer's own career page, not sites like LinkedIn, Indeed or Upwork.
                The text goes to an LLM provider.
              </p>
              <textarea
                id="posting"
                aria-describedby="posting-notice"
                rows={8}
                className="input"
                value={text}
                onChange={(event) => setText(event.target.value)}
                required
              />
              <button type="submit" className="btn btn-primary" disabled={saving || !text.trim()}>
                Add posting
              </button>
            </form>
          )}
          {error && (
            <p role="alert" className="banner banner-alert">
              {error}
            </p>
          )}
          <PausedSteps refreshOn={postings} />
          <SearchNotices search={search} firstRun={postings?.length === 0} />
          {noMatchesThisTime && (
            <div className="card">
              <h2>No Matches this time</h2>
              <p className="small muted">
                {filtered.length} {filtered.length === 1 ? "posting was" : "postings were"} filtered out. Widen your
                Location Preference or add employers to your Watchlist.
              </p>
              <button className="btn btn-small" onClick={() => setShowFiltered(true)}>
                View filtered postings
              </button>
            </div>
          )}
          {profileChanged > 0 && (
            <p role="status" className="banner banner-warning">
              <b>Your Profile changed.</b> {profileChanged} open {profileChanged === 1 ? "Match shows" : "Matches show"}{" "}
              Profile changed. Nothing rescores automatically: tick the ones to Rescore, and you'll see the cost first.
            </p>
          )}
          <Matches
            postings={rated}
            watchlist={<Watchlist search={search} />}
            pending={
              !!postings?.length && (
                <PendingPostings
                  notRated={shown}
                  waiting={waiting}
                  filtered={filtered}
                  showFiltered={showFiltered}
                  onShowFiltered={setShowFiltered}
                  onDelete={deletePosting}
                  onRetry={retryRating}
                />
              )
            }
            explained={postings?.length === 0 || noMatchesThisTime}
            onAddToProfile={(draft) => {
              setEvidenceDraft(draft);
              setView("profile");
            }}
            onApply={applyTo}
            onDelete={deletePosting}
            onRescored={refreshPostings}
          />
        </div>
      </Frame>
    );

  return (
    // Applications, Profile and Eval Runs draw their own headers, for the actions only they hold.
    <Frame view={view} name={profileName} onNavigate={navigate} header={!OWN_HEADERS.includes(view)}>
      {view === "applications" && <Applications onOpen={setApplicationId} onBrowse={() => navigate("postings")} />}
      {view === "funnel" && <Funnel />}
      {view === "profile" && (
        <Profile key={evidenceDraft} draft={evidenceDraft} onEverythingDeleted={() => setPostings([])} />
      )}
      {view === "evals" && <EvalRuns />}
      {view === "spending" && (
        <div className="settings-grid">
          <Spending />
          <ModelSettings>
            <StepModels />
          </ModelSettings>
          <CheckInEmailSettings />
        </div>
      )}
    </Frame>
  );
}

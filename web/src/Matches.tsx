import { useEffect, useId, useRef, useState } from "react";
import type { ReactNode } from "react";
import { send } from "./api";
import { ConfirmDelete } from "./ConfirmDelete";
import { BAND_PILLS, KINDS, RESULTS, dollars } from "./labels";
import type { Band, Kind, Result } from "./labels";

export type { Band };
export type RatingState = "rated" | "rating" | "waiting";

export type Requirement = {
  requirement: string;
  kind: Kind;
  quote: string | null;
  result: Result;
  evidence: string[];
  gap: string | null;
  profile_field?: string | null;
};

export type Match = {
  band: Band;
  nice_met: number;
  reasons: string[];
  gaps: string[];
  profile_prompts: string[];
  requirements: Requirement[];
  // The Profile changed since this rating, and how: null when it wasn't recorded.
  profile_changed?: boolean;
  profile_change?: ProfileChange | null;
  // The Band before the latest Rescore, when that Rescore changed it.
  previous_band?: Band | null;
};

export type PostingOrigin = {
  source: string;
  employer?: string | null;
  created_at: string;
  // The original publish date from the Source; pasted postings have none.
  posted_on?: string | null;
  date_provided?: boolean;
  credit_url?: string | null;
  credit_text?: string | null;
};

export type RatedPosting = PostingOrigin & {
  id: string;
  title: string;
  // How the posting's pay compares with the Minimum Pay, when it says.
  salary_note?: string | null;
  posting_type: "employment" | "freelance" | null;
  match: Match;
  // The Application started by clicking Apply, if there is one.
  application_id?: string | null;
  // A Rescore of its Match is queued or running.
  rescoring?: boolean;
  // In the same state or region as a place the person chose, rather than in it.
  nearby?: boolean;
};


type Estimate = {
  // The Matches that may be Rescored: all a confirmed Rescore sends.
  ids: string[];
  count: number;
  full_ratings: number;
  cost_usd: string;
  model: string | null;
  free: boolean;
};

// Rescoring costs model calls, so the estimate comes first and nothing runs until it's confirmed.
function RescoreDialog({ ids, onDone, onCancel }: { ids: string[]; onDone: () => void; onCancel: () => void }) {
  const [estimate, setEstimate] = useState<Estimate | null>(null);
  const [error, setError] = useState("");
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => box.current?.focus(), []);
  // The same Matches give a new array each render, so the estimate is fetched again only when they change.
  const key = ids.join(",");
  useEffect(() => {
    send<Estimate>(
      "POST",
      "/api/rescore/estimate",
      { job_posting_ids: ids },
      "We couldn't work out what this would cost. Try again.",
    ).then((result) => (result.ok ? setEstimate(result.data) : setError(result.message)));
  }, [key]);

  async function confirm() {
    const result = await send(
      "POST",
      "/api/rescore",
      { job_posting_ids: estimate!.ids },
      "We couldn't start the Rescore. Try again.",
    );
    if (!result.ok) {
      setError(result.message);
      return;
    }
    onDone();
  }

  const matches = (n: number) => `${n} ${n === 1 ? "Match" : "Matches"}`;
  return (
    <div ref={box} tabIndex={-1} role="alertdialog" aria-label="Rescore" className="rescore-dialog">
      {error && <p role="alert">{error}</p>}
      {!estimate && !error && <p>Working out the cost…</p>}
      {estimate && estimate.count === 0 && <p>None of these can be Rescored: a Match you've applied to keeps its rating.</p>}
      {estimate && estimate.count > 0 && (
        <>
          <p>
            {estimate.model === null ? (
              <>No model can take a Rescore right now. Check your model settings, then try again.</>
            ) : (
              <>
                <b>
                  Rescore {matches(estimate.count)}{" "}
                  {estimate.free ? `free with ${estimate.model}` : `for about ${dollars(estimate.cost_usd)} with ${estimate.model}`}
                  ?
                </b>{" "}
                It judges the Requirements already read from each posting against your Profile now. If that model
                fails, the next one on your Fallback List takes over, which may cost more.
              </>
            )}
          </p>
          {estimate.full_ratings > 0 && (
            <p className="small">
              {matches(estimate.full_ratings)} {estimate.full_ratings === 1 ? "was" : "were"} rated before Rescore
              existed, so {estimate.full_ratings === 1 ? "it's" : "they're"} rated in full this once, which costs a
              little more.
            </p>
          )}
          {estimate.count < ids.length && (
            <p className="small">
              {matches(ids.length - estimate.count)} you've applied to keep their rating.
            </p>
          )}
        </>
      )}
      <div className="row">
        <button
          className="btn btn-small btn-primary"
          disabled={!estimate || estimate.count === 0 || estimate.model === null}
          onClick={confirm}
        >
          Rescore
        </button>
        <button className="btn btn-small" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </div>
  );
}

const BANDS: Band[] = ["High", "Medium", "Low"];
const RESULT_PILLS: Record<Result, string> = {
  met: "pill pill-green",
  partial: "pill pill-amber",
  missing: "pill pill-red",
  unknown: "pill pill-red",
};
const DAY_MS = 86_400_000;

export function age(posting: PostingOrigin): string {
  if (posting.date_provided === false) return "Date not provided";
  const verb = posting.posted_on ? "Posted" : "Added";
  const days = Math.floor((Date.now() - new Date(posting.posted_on ?? posting.created_at).getTime()) / DAY_MS);
  return days < 1 ? `${verb} today` : `${verb} ${days} ${days === 1 ? "day" : "days"} ago`;
}

type ProfileChange = "added" | "deleted" | "both";

const PROFILE_CHANGES: Record<ProfileChange | "unrecorded", string> = {
  added: "Evidence you added may cover a Requirement this rating found missing.",
  deleted: "Evidence this rating relied on was deleted.",
  both: "you added Evidence that may cover a missing Requirement, and deleted Evidence this rating relied on.",
  unrecorded: "your Evidence changed since this rating.",
};

export function Origin({ posting }: { posting: PostingOrigin }) {
  // A Source's credit reads on from the employer: "on Greenhouse job board", "via Jobicy".
  const credit = posting.credit_text ?? `on ${posting.source}`;
  const name = posting.employer ? `${posting.employer} ${credit}` : (posting.credit_text ?? posting.source);
  return posting.credit_url ? (
    <a href={posting.credit_url} target="_blank" rel="noreferrer noopener">
      {name}
    </a>
  ) : (
    <span>{name}</span>
  );
}

// The Band, the kind of work, Nearby and Profile changed, as pills.
function Badges({ posting }: { posting: RatedPosting }) {
  return (
    <span className="tags">
      <span className={BAND_PILLS[posting.match.band]}>{posting.match.band}</span>
      {posting.posting_type && (
        <span className="pill">{posting.posting_type === "freelance" ? "Freelance" : "Employment"}</span>
      )}
      {posting.nearby && (
        <span className="pill pill-cyan" title="In the same state or region as a place you chose, rather than in it">
          Nearby
        </span>
      )}
      {posting.match.profile_changed && <span className="pill pill-amber">Profile changed</span>}
    </span>
  );
}

export function deleteQuestion(posting: { application_id?: string | null }): string {
  return posting.application_id
    ? "Delete this Job Posting? Its Application and Application Pack go too."
    : "Delete this Job Posting?";
}

// How many Requirements are Met, of all of them, as a ring; Partial and Unknown aren't Met.
function Ring({ met, total }: { met: number; total: number }) {
  const r = 26;
  const length = 2 * Math.PI * r;
  const filled = total ? (length * met) / total : 0;
  return (
    <div className="ring" role="img" aria-label={`Requirements met: ${met} of ${total}`}>
      <svg viewBox="0 0 64 64" width="72" height="72" aria-hidden="true">
        <circle cx="32" cy="32" r={r} className="ring-track" />
        <circle
          cx="32"
          cy="32"
          r={r}
          className="ring-fill"
          strokeDasharray={`${filled} ${length}`}
          transform="rotate(-90 32 32)"
        />
      </svg>
      <span className="ring-text" aria-hidden="true">
        <span className="mono">
          {met} of {total}
        </span>
        <span className="ring-label">Requirements met</span>
      </span>
    </div>
  );
}

// "No Hard Blockers", "Hard Blockers met", or each Hard Blocker not Met with its Result.
function HardBlockers({ requirements }: { requirements: Requirement[] }) {
  const blockers = requirements.filter((r) => r.kind === "hard_blocker");
  const unmet = blockers.filter((r) => r.result !== "met");
  if (!blockers.length) return <p className="small muted">No Hard Blockers</p>;
  if (!unmet.length) return <p className="small hard-ok">Hard Blockers met</p>;
  return (
    <p className="small hard-unmet">
      Hard Blocker not met: {unmet.map((r) => `${r.requirement} (${RESULTS[r.result]})`).join(", ")}
    </p>
  );
}

// The middle column: the Fit card, then Why it fits and Held back by. rescoreDialog: the cost
// question, when this card's Rescore opened it.
function Fit({
  posting,
  onApply,
  onRescore,
  rescoreDialog,
}: {
  posting: RatedPosting;
  onApply: (posting: RatedPosting) => void;
  onRescore: () => void;
  rescoreDialog: ReactNode;
}) {
  const { match } = posting;
  const met = match.requirements.filter((r) => r.result === "met").length;
  const heading = useId();
  return (
    <div className="stack">
      <section aria-labelledby={heading} className="card fit">
        <h2 id={heading}>{posting.title}</h2>
        <p className="small muted">
          <Origin posting={posting} /> · {age(posting)}
        </p>
        {posting.salary_note && <p className="small salary-note">{posting.salary_note}</p>}
        <div className="fit-summary">
          <Ring met={met} total={match.requirements.length} />
          <div className="stack">
            <Badges posting={posting} />
            <HardBlockers requirements={match.requirements} />
          </div>
        </div>
        <button className="btn btn-primary fit-apply" onClick={() => onApply(posting)}>
          {posting.application_id ? "Open Application Pack" : "Apply"}
        </button>
        <p className="small muted">Apply writes your Application Pack. Nothing is submitted.</p>
        {!posting.application_id &&
          (posting.rescoring ? (
            <p className="small">Rescoring…</p>
          ) : (
            <div className="row">
              <button className="btn btn-small" onClick={onRescore}>
                Rescore
              </button>
              <span className="small muted">Judges it again against your Profile now. You'll see the cost first.</span>
            </div>
          ))}
        {rescoreDialog}
        {match.previous_band && match.previous_band !== match.band && (
          <p className="small">Rescored: was {match.previous_band}.</p>
        )}
        {match.profile_changed && (
          <p className="small banner banner-warning">
            Profile changed: {PROFILE_CHANGES[match.profile_change ?? "unrecorded"]} A Rescore judges it against your
            Profile now.
          </p>
        )}
        <p className="small muted disclaimer">
          Interview Likelihood is an estimate of how well your Evidence covers the posting. It doesn't predict the
          employer's decision.
        </p>
      </section>
      <section className="card">
        <h3>Why it fits</h3>
        <ul className="fit-list">
          {match.reasons.map((reason) => (
            <li key={reason}>{reason}</li>
          ))}
        </ul>
      </section>
      {(match.gaps.length > 0 || match.profile_prompts.length > 0) && (
        <section className="card">
          <h3>Held back by</h3>
          <ul className="fit-list held-back">
            {match.gaps.map((gap) => (
              <li key={gap}>{gap}</li>
            ))}
            {match.profile_prompts.map((ask) => (
              <li key={ask} className="prompt">
                {ask}
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}

// The right column: each Requirement, its Result and the Evidence behind it, and Delete Posting.
function RequirementResults({
  posting,
  onAddToProfile,
  onDelete,
}: {
  posting: RatedPosting;
  onAddToProfile: (draft: string) => void;
  onDelete: (posting: RatedPosting) => void;
}) {
  const heading = useId();
  return (
    <section aria-labelledby={heading} className="card requirements">
      <div className="card-head">
        <h2 id={heading}>Requirement Results</h2>
        <ConfirmDelete label="Delete Posting" question={deleteQuestion(posting)} onConfirm={() => onDelete(posting)} />
      </div>
      {posting.match.requirements.map((r) => (
        <div key={`${r.kind}-${r.requirement}`} className="requirement">
          <div className="requirement-head">
            <b>{r.requirement}</b>
            <span className={r.kind === "hard_blocker" ? "pill pill-amber" : "pill"}>{KINDS[r.kind]}</span>
            <span className={RESULT_PILLS[r.result]}>{RESULTS[r.result]}</span>
          </div>
          <div className="quote small">{r.quote ? `“${r.quote}”` : "Taken as required: the posting names no language"}</div>
          {r.gap && <div className="small muted">{r.gap}</div>}
          {r.evidence.length > 0 ? (
            <ul className="evidence">
              {r.evidence.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          ) : r.profile_field ? (
            <div className="row">
              <span className="small muted">Not in your Profile</span>
              <button className="btn btn-small" onClick={() => onAddToProfile("")}>
                Update your Profile
              </button>
            </div>
          ) : (
            <div className="row">
              <span className="small muted">No Evidence found</span>
              <button className="btn btn-small" onClick={() => onAddToProfile(r.requirement)}>
                Add to Profile
              </button>
            </div>
          )}
        </div>
      ))}
    </section>
  );
}

export function Matches({
  postings,
  watchlist,
  pending,
  explained = false,
  onAddToProfile,
  onApply,
  onDelete,
  onRescored,
}: {
  postings: RatedPosting[];
  // Shown above the Matches card, in the left column.
  watchlist?: ReactNode;
  // The postings not rated yet and the Filtered Postings, at the foot of the Matches card.
  pending?: ReactNode;
  // A card above already says why there are no Matches, so the Matches card doesn't repeat it.
  explained?: boolean;
  // Opens the Profile, with an Evidence item started from `draft` when it isn't empty.
  onAddToProfile: (draft: string) => void;
  // Starts the posting's Application, or opens the one already started.
  onApply: (posting: RatedPosting) => void;
  onDelete: (posting: RatedPosting) => void;
  // A Rescore started, so the list should refresh to follow it.
  onRescored?: () => void;
}) {
  const [showLow, setShowLow] = useState(false);
  const [ticked, setTicked] = useState<Set<string>>(new Set());
  // The Matches the Rescore dialog is open for, and whether the Fit card or the list opened it.
  const [dialog, setDialog] = useState<{ ids: string[]; inFit: boolean } | null>(null);
  const sorted = [...postings].sort(
    (a, b) => BANDS.indexOf(a.match.band) - BANDS.indexOf(b.match.band) || b.match.nice_met - a.match.nice_met,
  );
  const [selectedId, setSelectedId] = useState<string | null>(null);
  // Nothing is selected until the person picks a Match, nor once the picked one is gone.
  const selected = sorted.find((p) => p.id === selectedId);
  const prompt = useRef<HTMLParagraphElement>(null);
  // A picked Match deleted from its own detail takes the focus with it, so the prompt gets it.
  useEffect(() => {
    if (selectedId && !selected && document.activeElement === document.body) prompt.current?.focus();
  }, [selectedId, selected]);
  // A Match already applied to keeps the rating it had at Apply.
  const open = sorted.filter((p) => !p.application_id);
  // Ticks on Matches since deleted or applied to don't count.
  const tickedOpen = open.filter((p) => ticked.has(p.id)).map((p) => p.id);
  const allTicked = open.length > 0 && tickedOpen.length === open.length;
  const tick = (id: string, on: boolean) =>
    setTicked((before) => {
      const next = new Set(before);
      if (on) next.add(id);
      else next.delete(id);
      return next;
    });
  const inBand = (band: Band) => sorted.filter((p) => p.match.band === band);
  const counts = (["High", "Medium"] as const)
    .filter((band) => inBand(band).length)
    .map((band) => `${inBand(band).length} ${band}`)
    .join(" · ");
  const rescoreDialog = dialog && (
    <RescoreDialog
      ids={dialog.ids}
      onCancel={() => setDialog(null)}
      onDone={() => {
        setDialog(null);
        setTicked(new Set());
        onRescored?.();
      }}
    />
  );

  const row = (posting: RatedPosting) => (
    <div key={posting.id} className={posting.id === selected?.id ? "match-row selected" : "match-row"}>
      {!posting.application_id && (
        <input
          type="checkbox"
          aria-label={`Select ${posting.title}`}
          checked={ticked.has(posting.id)}
          onChange={(event) => tick(posting.id, event.target.checked)}
        />
      )}
      <div className="match-body">
        <button
          className="match-title"
          aria-label={`View ${posting.title}`}
          aria-current={posting.id === selected?.id ? "true" : undefined}
          onClick={() => setSelectedId(posting.id)}
        >
          {posting.title}
        </button>
        <Badges posting={posting} />
        <span className="small muted">
          <Origin posting={posting} /> · {age(posting)}
        </span>
      </div>
      {posting.rescoring && <span className="small muted">Rescoring…</span>}
      {!posting.application_id && !posting.rescoring && (
        <button
          className="btn btn-small"
          aria-label={`Rescore ${posting.title}`}
          onClick={() => setDialog({ ids: [posting.id], inFit: false })}
        >
          Rescore
        </button>
      )}
    </div>
  );

  return (
    <div className="postings-grid">
      <div className="stack">
        {watchlist}
        {/* With no Matches, nothing pending and the reason given above, there's no card to show. */}
        {(sorted.length > 0 || pending || !explained) && (
          <section aria-label="Matches" className="card">
            <div className="card-head">
              <h2>Matches</h2>
              {counts && <span className="small muted mono">{counts}</span>}
            </div>
            {open.length > 0 && (
              <div className="row bulk">
                <label className="check small">
                  <input
                    type="checkbox"
                    checked={allTicked}
                    onChange={(event) => setTicked(event.target.checked ? new Set(open.map((p) => p.id)) : new Set())}
                  />
                  Select all you haven't applied to
                </label>
                {tickedOpen.length > 0 && (
                  <button
                    className="btn btn-small btn-primary"
                    onClick={() => setDialog({ ids: tickedOpen, inFit: false })}
                  >
                    Rescore selected ({tickedOpen.length})
                  </button>
                )}
                <span className="small muted">Nothing rescores automatically.</span>
              </div>
            )}
            {dialog && !dialog.inFit && rescoreDialog}
            {!sorted.length && !explained && <p className="small muted">No Matches yet.</p>}
            {(["High", "Medium"] as const).map(
              (band) =>
                inBand(band).length > 0 && (
                  <div key={band}>
                    <h3 className="band-heading">
                      {band} ({inBand(band).length})
                    </h3>
                    {inBand(band).map(row)}
                  </div>
                ),
            )}
            {inBand("Low").length > 0 && (
              <>
                <button className="btn btn-small btn-ghost" aria-expanded={showLow} onClick={() => setShowLow(!showLow)}>
                  {showLow ? "Hide" : "Show"} Low ({inBand("Low").length})
                </button>
                {showLow && inBand("Low").map(row)}
              </>
            )}
            {pending}
          </section>
        )}
      </div>
      {!selected && sorted.length > 0 && (
        <p ref={prompt} tabIndex={-1} className="card small muted">
          Pick a Match to see why it fits.
        </p>
      )}
      {selected && (
        <>
          <Fit
            posting={selected}
            onApply={onApply}
            onRescore={() => setDialog({ ids: [selected.id], inFit: true })}
            rescoreDialog={dialog?.inFit && rescoreDialog}
          />
          <RequirementResults posting={selected} onAddToProfile={onAddToProfile} onDelete={onDelete} />
        </>
      )}
    </div>
  );
}

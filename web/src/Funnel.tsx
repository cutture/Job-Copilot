import { useEffect, useId, useRef, useState } from "react";
import { load, send } from "./api";
import { BAND_PILLS, OUTCOMES } from "./labels";
import type { Band, Outcome } from "./labels";

type Stages = {
  matches: number;
  apply_clicks: number;
  submitted: number;
  // Submitted with an Outcome, and still waiting for one.
  reported: number;
  waiting: number;
  // An Offer counts as an Interview too.
  interviews: number;
  offers: number;
};
type BandRow = { band: Band; reported: number; interviews: number; waiting: number; judged: boolean };
type FunnelData = { sources: (Stages & { source: string })[]; total: Stages; bands: BandRow[] };
type CheckIn = { application_id: string; title: string; employer: string | null; submitted_at: string };

// A stage as a share of the one before it; none until the earlier stage has any.
function share(part: number, whole: number): number | null {
  return whole ? Math.round((100 * part) / whole) : null;
}

// A rate between two stages; nothing to show until the earlier stage has any.
function rate(part: number, whole: number): string {
  const percent = share(part, whole);
  return percent === null ? "no rate yet" : `${percent}%`;
}

function StageRow({ label, stages }: { label: string; stages: Stages }) {
  return (
    <tr>
      <th scope="row">{label}</th>
      <td className="num">{stages.matches}</td>
      <td className="num">
        {stages.apply_clicks} <small className="muted">({rate(stages.apply_clicks, stages.matches)})</small>
      </td>
      <td className="num">
        {stages.submitted} <small className="muted">({rate(stages.submitted, stages.apply_clicks)})</small>
      </td>
      <td className="num">
        {stages.interviews}{" "}
        <small className="muted">
          ({rate(stages.interviews, stages.reported)} of {stages.reported} reported)
        </small>
      </td>
      <td className="num">
        {stages.offers} <small className="muted">({rate(stages.offers, stages.interviews)})</small>
      </td>
      <td className="num">{stages.waiting}</td>
    </tr>
  );
}

// One card per stage from the All Sources row: its count, its rate from the stage before, and a bar that long.
// Matches start the Funnel, so their bar is full once there are any, with no rate.
function Summary({ total }: { total: Stages }) {
  // A stage's rate line: the same rate the table shows, or "no rate yet" while the stage before is empty.
  const rated = (percent: number | null, of: string, unrated = "no rate yet") =>
    percent === null ? unrated : `${percent}% ${of}`;
  const clicks = share(total.apply_clicks, total.matches);
  const submitted = share(total.submitted, total.apply_clicks);
  // Interviews are out of Outcomes reported, which the card names even before there's a rate.
  const interviews = share(total.interviews, total.reported);
  const reported = `of ${total.reported} reported`;
  const offers = share(total.offers, total.interviews);
  const stages: { label: string; count: number; bar: number | null; note?: string }[] = [
    { label: "Matches", count: total.matches, bar: total.matches ? 100 : 0 },
    { label: "Apply clicks", count: total.apply_clicks, bar: clicks, note: rated(clicks, "of Matches") },
    { label: "Submitted", count: total.submitted, bar: submitted, note: rated(submitted, "of Apply clicks") },
    {
      label: "Interviews",
      count: total.interviews,
      bar: interviews,
      note: rated(interviews, reported, `no rate yet · ${reported}`),
    },
    { label: "Offers", count: total.offers, bar: offers, note: rated(offers, "of Interviews") },
  ];
  return (
    <section aria-label="Summary" className="stats">
      {stages.map(({ label, count, bar, note }) => (
        <div key={label} className="card">
          <p className="card-label">{label}</p>
          <p className="stat-value mono">{count}</p>
          {note && <p className="small muted">{note}</p>}
          <div className="bar" aria-hidden="true">
            <span style={{ width: `${bar ?? 0}%` }} />
          </div>
        </div>
      ))}
    </section>
  );
}

// How the search is working: each stage counted from the person's own records, split by Source.
export function Funnel() {
  const [funnel, setFunnel] = useState<FunnelData | null>(null);
  const [error, setError] = useState("");
  const stagesHeading = useId();
  const bandsHeading = useId();
  useEffect(() => {
    load<FunnelData>("/api/funnel", "We couldn't load the Funnel. Try refreshing the page.").then((result) =>
      result.ok ? setFunnel(result.data) : setError(result.message),
    );
  }, []);

  if (error) return <p role="alert">{error}</p>;
  if (!funnel) return <p className="muted">Loading the Funnel…</p>;
  return (
    <div className="stack">
      <p className="small muted">
        Counted from your own records. Outcomes are what you report. A Submitted Application still waiting for an
        Outcome is counted apart, never as a miss, so Interviews are out of Outcomes reported.
      </p>
      <Summary total={funnel.total} />
      <section className="card table-card">
        <h2 id={stagesHeading}>Stages by Source</h2>
        <table className="table" aria-labelledby={stagesHeading}>
          <thead>
            <tr>
              <th scope="col">Source</th>
              <th scope="col" className="num">Matches</th>
              <th scope="col" className="num">Apply clicks</th>
              <th scope="col" className="num">Submitted</th>
              <th scope="col" className="num">Interviews</th>
              <th scope="col" className="num">Offers</th>
              <th scope="col" className="num">Waiting for an Outcome</th>
            </tr>
          </thead>
          <tbody>
            {funnel.sources.map((row) => (
              <StageRow key={row.source} label={row.source} stages={row} />
            ))}
            <StageRow label="All Sources" stages={funnel.total} />
          </tbody>
        </table>
        {funnel.total.waiting > 0 && (
          <p className="small muted">
            {funnel.total.waiting} Submitted {funnel.total.waiting === 1 ? "is" : "are"} still waiting for an Outcome.
          </p>
        )}
      </section>
      <section className="card table-card">
        <h2 id={bandsHeading}>Interviews by Band</h2>
        <p className="small muted">
          The Band each Application had when you applied, against the Outcomes you've reported. A Band is an estimate
          of how well your Evidence covers a posting, not a prediction, so it's never shown as a percentage.
        </p>
        <table className="table" aria-labelledby={bandsHeading}>
          <thead>
            <tr>
              <th scope="col">Band</th>
              <th scope="col" className="num">Outcomes reported</th>
              <th scope="col" className="num">Interviews</th>
              <th scope="col" className="num">Waiting for an Outcome</th>
            </tr>
          </thead>
          <tbody>
            {funnel.bands.map((row) => (
              <tr key={row.band}>
                <th scope="row">
                  <span className={BAND_PILLS[row.band]}>{row.band}</span>
                </th>
                <td className="num">{row.reported}</td>
                <td className="num">
                  {row.interviews} of {row.reported} reported{!row.judged && " · too few to judge"}
                </td>
                <td className="num">{row.waiting}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </div>
  );
}

// On the dashboard: Submitted Applications the API says have waited long enough for an Outcome.
export function CheckIns() {
  const [checkIns, setCheckIns] = useState<CheckIn[]>([]);
  const [error, setError] = useState("");
  const [loadFailed, setLoadFailed] = useState(false);
  const [showAll, setShowAll] = useState(false);
  const pill = useRef<HTMLElement>(null);
  const toggle = useRef<HTMLButtonElement>(null);
  // The rest close with Escape, which returns to "+N more", or a click outside; and once none are left.
  useEffect(() => {
    if (!showAll) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      setShowAll(false);
      toggle.current?.focus();
    };
    const onClick = (event: MouseEvent) => {
      if (!pill.current?.contains(event.target as Node)) setShowAll(false);
    };
    document.addEventListener("keydown", onKey);
    document.addEventListener("mousedown", onClick);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("mousedown", onClick);
    };
  }, [showAll]);
  useEffect(() => {
    if (checkIns.length < 2) setShowAll(false);
  }, [checkIns.length]);

  function loadCheckIns() {
    setLoadFailed(false);
    // The failure has its own message, with a Retry button.
    load<CheckIn[]>("/api/check-ins", "We couldn't check for Applications waiting on an Outcome.").then((result) => {
      if (result.ok) setCheckIns(Array.isArray(result.data) ? result.data : []);
      else setLoadFailed(true);
    });
  }
  useEffect(loadCheckIns, []);
  // A Check-in email's link opens the app at #check-in.
  useEffect(() => {
    if (checkIns.length && window.location.hash === "#check-in")
      document.getElementById("check-in")?.scrollIntoView?.();
  }, [checkIns.length]);

  async function report(checkIn: CheckIn, outcome: Outcome) {
    setError("");
    const result = await send(
      "PUT",
      `/api/applications/${checkIn.application_id}/outcome`,
      { outcome },
      "We couldn't save the Outcome. Try again.",
    );
    if (!result.ok) {
      setError(result.message);
      return;
    }
    setCheckIns((before) => before.filter((c) => c.application_id !== checkIn.application_id));
  }

  if (loadFailed)
    return (
      <p role="alert" className="pill pill-amber">
        We couldn't check for Applications waiting on an Outcome.{" "}
        <button className="btn btn-small" onClick={loadCheckIns}>
          Retry
        </button>
      </p>
    );
  if (!checkIns.length) return null;
  const [oldest, ...rest] = checkIns;
  // One waiting Application: its name, when it was Submitted, and the four Outcomes.
  const ask = (checkIn: CheckIn) => (
    <div
      key={checkIn.application_id}
      role="group"
      aria-label={checkIn.employer ? `${checkIn.title} at ${checkIn.employer}` : checkIn.title}
      className="check-in-row"
    >
      <span>
        <b>
          {checkIn.title}
          {checkIn.employer && ` at ${checkIn.employer}`}
        </b>{" "}
        <span className="muted">· Submitted {new Date(checkIn.submitted_at).toLocaleDateString()}</span>
      </span>
      <span role="group" aria-label="Report Outcome" className="row">
        {(Object.keys(OUTCOMES) as Outcome[]).map((outcome) => (
          <button key={outcome} className="btn btn-small" onClick={() => report(checkIn, outcome)}>
            {OUTCOMES[outcome]}
          </button>
        ))}
      </span>
    </div>
  );
  return (
    <section
      ref={pill}
      id="check-in"
      aria-label="Check-in"
      className="check-in"
      title="These were Submitted more than 14 days ago with no Outcome yet."
    >
      <span className="check-in-title">Did you hear back?</span>
      <span className="sr-only"> These were Submitted more than 14 days ago with no Outcome yet.</span>
      {ask(oldest)}
      {rest.length > 0 && (
        <button
          ref={toggle}
          className="btn btn-small btn-ghost"
          aria-expanded={showAll}
          onClick={() => setShowAll(!showAll)}
        >
          +{rest.length} more
        </button>
      )}
      {showAll && rest.length > 0 && <div className="check-in-more">{rest.map(ask)}</div>}
      {error && (
        <p role="alert" className="small">
          {error}
        </p>
      )}
    </section>
  );
}

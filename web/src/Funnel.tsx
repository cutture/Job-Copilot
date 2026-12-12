import { useEffect, useRef, useState } from "react";
import type { CSSProperties } from "react";
import { load, send } from "./api";
import { OUTCOMES } from "./labels";
import type { Outcome } from "./labels";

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
type BandRow = { band: "High" | "Medium" | "Low"; reported: number; interviews: number; waiting: number; judged: boolean };
type FunnelData = { sources: (Stages & { source: string })[]; total: Stages; bands: BandRow[] };
type CheckIn = { application_id: string; title: string; employer: string | null; submitted_at: string };

const cell: CSSProperties = { padding: "4px 10px", textAlign: "right", borderBottom: "1px solid #e4e7eb" };
const head: CSSProperties = { ...cell, fontWeight: 600 };

// A rate between two stages; nothing to show until the earlier stage has any.
function rate(part: number, whole: number): string {
  return whole ? `${Math.round((100 * part) / whole)}%` : "no rate yet";
}

function StageRow({ label, stages }: { label: string; stages: Stages }) {
  return (
    <tr>
      <th scope="row" style={{ ...head, textAlign: "left" }}>{label}</th>
      <td style={cell}>{stages.matches}</td>
      <td style={cell}>
        {stages.apply_clicks} <small>({rate(stages.apply_clicks, stages.matches)})</small>
      </td>
      <td style={cell}>
        {stages.submitted} <small>({rate(stages.submitted, stages.apply_clicks)})</small>
      </td>
      <td style={cell}>
        {stages.interviews} <small>({rate(stages.interviews, stages.reported)} of {stages.reported} reported)</small>
      </td>
      <td style={cell}>
        {stages.offers} <small>({rate(stages.offers, stages.interviews)})</small>
      </td>
      <td style={cell}>{stages.waiting}</td>
    </tr>
  );
}

// How the search is working: each stage counted from the person's own records, split by Source.
export function Funnel() {
  const [funnel, setFunnel] = useState<FunnelData | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    load<FunnelData>("/api/funnel", "We couldn't load the Funnel. Try refreshing the page.").then((result) =>
      result.ok ? setFunnel(result.data) : setError(result.message),
    );
  }, []);

  if (error) return <p role="alert">{error}</p>;
  if (!funnel) return <p>Loading the Funnel…</p>;
  return (
    <section>
      <h2>Funnel</h2>
      <p style={{ fontSize: 13 }}>
        Counted from your own records. Outcomes are what you report. A Submitted Application still waiting for an
        Outcome is counted apart, never as a miss, so Interviews are out of Outcomes reported.
      </p>
      <table style={{ borderCollapse: "collapse" }}>
        <caption style={{ textAlign: "left", fontWeight: 600 }}>Stages by Source</caption>
        <thead>
          <tr>
            <th scope="col" style={{ ...head, textAlign: "left" }}>Source</th>
            <th scope="col" style={head}>Matches</th>
            <th scope="col" style={head}>Apply clicks</th>
            <th scope="col" style={head}>Submitted</th>
            <th scope="col" style={head}>Interviews</th>
            <th scope="col" style={head}>Offers</th>
            <th scope="col" style={head}>Waiting for an Outcome</th>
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
        <p style={{ fontSize: 13 }}>
          {funnel.total.waiting} Submitted {funnel.total.waiting === 1 ? "is" : "are"} still waiting for an Outcome.
        </p>
      )}
      <h3>Interviews by Band</h3>
      <p style={{ fontSize: 13 }}>
        The Band each Application had when you applied, against the Outcomes you've reported. A Band is an estimate of
        how well your Evidence covers a posting, not a prediction, so it's never shown as a percentage.
      </p>
      <table style={{ borderCollapse: "collapse" }}>
        <caption style={{ textAlign: "left", fontWeight: 600 }}>Interviews by Band</caption>
        <thead>
          <tr>
            <th scope="col" style={{ ...head, textAlign: "left" }}>Band</th>
            <th scope="col" style={head}>Outcomes reported</th>
            <th scope="col" style={head}>Interviews</th>
            <th scope="col" style={head}>Waiting for an Outcome</th>
          </tr>
        </thead>
        <tbody>
          {funnel.bands.map((row) => (
            <tr key={row.band}>
              <th scope="row" style={{ ...head, textAlign: "left" }}>{row.band}</th>
              <td style={cell}>{row.reported}</td>
              <td style={cell}>
                {row.interviews} of {row.reported} reported{!row.judged && " · too few to judge"}
              </td>
              <td style={cell}>{row.waiting}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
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

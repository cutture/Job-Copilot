import { useEffect, useId, useState } from "react";
import { load } from "./api";
import { OUTCOMES, deletionNotice, dollars } from "./labels";
import type { Outcome } from "./labels";

type ApplicationRow = {
  id: string;
  title: string;
  employer: string | null;
  source: string;
  status: "generating" | "waiting" | "ready" | "reviewed" | "submitted" | "no_pack";
  submitted_at: string | null;
  // Submitted with the person's own resume, with no Application Pack.
  own_resume: boolean;
  outcome: Outcome | null;
  cost_usd: string;
  // When a never-submitted Pack is deleted, unless the Application is opened first.
  deletes_on?: string | null;
};

const STATUSES = {
  generating: "Writing the Pack",
  waiting: "Pack waiting",
  ready: "Ready for review",
  reviewed: "Reviewed",
  submitted: "Submitted",
  no_pack: "No Pack",
};
const STATUS_PILLS: Record<ApplicationRow["status"], string> = {
  generating: "pill pill-cyan",
  waiting: "pill pill-amber",
  ready: "pill pill-cyan",
  reviewed: "pill pill-green",
  submitted: "pill pill-green",
  no_pack: "pill",
};
const OUTCOME_PILLS: Record<Outcome, string> = {
  interview: "pill pill-green",
  offer: "pill pill-green",
  rejected: "pill pill-red",
  no_response: "pill",
};

// A never-submitted Pack's countdown, in its last week.
function PackDeletionNotice({ deletesOn }: { deletesOn?: string | null }) {
  const notice = deletionNotice(deletesOn, "Its Pack", " unless you open it");
  return notice ? <div className="small muted">{notice}</div> : null;
}

// The four figures over the table, worked out from the Applications themselves.
function Summary({ rows }: { rows: ApplicationRow[] }) {
  const submitted = rows.filter((row) => row.submitted_at);
  // An Offer counts as an Interview too, as on the Funnel.
  const interviews = rows.filter((row) => row.outcome === "interview" || row.outcome === "offer").length;
  const costs = rows.map((row) => Number(row.cost_usd)).filter((cost) => cost > 0);
  const average = costs.length ? dollars(String(costs.reduce((a, b) => a + b, 0) / costs.length)) : "—";
  const stats: [string, string, string?][] = [
    ["Submitted", String(submitted.length)],
    ["Interviews", String(interviews)],
    ["Awaiting an Outcome", String(submitted.filter((row) => !row.outcome).length)],
    ["Avg Pack cost", average, costs.length ? `across ${costs.length} ${costs.length === 1 ? "Pack" : "Packs"}` : undefined],
  ];
  return (
    <section aria-label="Summary" className="stats">
      {stats.map(([label, value, note]) => (
        <div key={label} className="card">
          <p className="card-label">{label}</p>
          <p className="stat-value mono">{value}</p>
          {note && <p className="small muted">{note}</p>}
        </div>
      ))}
    </section>
  );
}

// Every Application, submitted or not; a row opens its Application Pack.
export function Applications({ onOpen, onBrowse }: { onOpen: (id: string) => void; onBrowse: () => void }) {
  const [rows, setRows] = useState<ApplicationRow[] | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    load<ApplicationRow[]>("/api/applications", "We couldn't load your Applications. Try refreshing the page.").then(
      (result) => (result.ok ? setRows(result.data) : setError(result.message)),
    );
  }, []);

  const heading = useId();
  const total = rows?.reduce((sum, row) => sum + Number(row.cost_usd), 0) ?? 0;
  return (
    <>
      <header className="page-header">
        <div>
          <p className="eyebrow">Job Copilot · Tracking</p>
          <h1>Applications</h1>
        </div>
        <div className="page-actions">
          {!!rows?.length && (
            <p className="header-total">
              <span className="small muted">AI cost of these Applications</span>{" "}
              <b className="mono">{dollars(String(total))}</b>
            </p>
          )}
          <button className="btn" onClick={onBrowse}>
            Browse Postings
          </button>
        </div>
      </header>
      {error && <p role="alert">{error}</p>}
      {!rows && !error && <p className="muted">Loading your Applications…</p>}
      {rows?.length === 0 && <p className="card">No Applications yet. Click Apply on a Match to start one.</p>}
      {!!rows?.length && (
        <>
          <Summary rows={rows} />
          <section className="card table-card">
            <h2 id={heading}>Your Applications</h2>
            <table className="table" aria-labelledby={heading}>
              <thead>
                <tr>
                  {["Job Posting", "Source", "Status", "Outcome", "Submitted", "Cost"].map((column) => (
                    <th key={column} scope="col" className={column === "Cost" ? "num" : undefined}>
                      {column}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => (
                  // The title's button is the way in by keyboard; a click anywhere else on the row opens it too.
                  <tr key={row.id} className="clickable" onClick={() => onOpen(row.id)}>
                    <th scope="row">
                      <button
                        className="link-button"
                        onClick={(event) => {
                          // The row would open it a second time.
                          event.stopPropagation();
                          onOpen(row.id);
                        }}
                      >
                        {row.title}
                        {row.employer && `, ${row.employer}`}
                      </button>
                    </th>
                    <td className="muted">{row.source}</td>
                    <td>
                      <span className={row.own_resume ? "pill pill-green" : STATUS_PILLS[row.status]}>
                        {row.own_resume ? "Submitted, no Pack" : STATUSES[row.status]}
                      </span>
                      <PackDeletionNotice deletesOn={row.deletes_on} />
                    </td>
                    <td>
                      {row.outcome ? (
                        <span className={OUTCOME_PILLS[row.outcome]}>{OUTCOMES[row.outcome]}</span>
                      ) : (
                        <span className="muted">None yet</span>
                      )}
                    </td>
                    <td className={row.submitted_at ? "" : "muted"}>
                      {row.submitted_at ? new Date(row.submitted_at).toLocaleString() : "Not yet"}
                    </td>
                    <td className="num">{dollars(row.cost_usd)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>
        </>
      )}
    </>
  );
}

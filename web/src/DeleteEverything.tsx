import { useState } from "react";
import { send } from "./api";

export type DeletionReport = { deleted: Record<string, number>; not_deleted: string[]; notes: string[] };

// The red card at the foot of the Profile: an export first, then a typed DELETE.
export function DeleteEverything({ onDeleted }: { onDeleted: (report: DeletionReport) => void }) {
  const [typed, setTyped] = useState("");
  const [includeEvalRuns, setIncludeEvalRuns] = useState(false);
  const [error, setError] = useState("");

  async function deleteEverything() {
    setError("");
    const result = await send<DeletionReport>(
      "POST",
      "/api/delete-everything",
      { confirm: typed, include_eval_runs: includeEvalRuns },
      "We couldn't delete everything. Nothing was deleted, so try again.",
    );
    if (!result.ok) {
      // With no answer, it may have finished before the connection dropped.
      setError(
        result.status === null
          ? "We couldn't reach Job Copilot, so we can't tell whether anything was deleted. Refresh the page to check."
          : result.message,
      );
      return;
    }
    onDeleted(result.data);
  }

  return (
    <section aria-labelledby="delete-heading" className="card danger-card stack">
      <h2 id="delete-heading">Delete Everything</h2>
      <p>
        This permanently deletes your Profile, Evidence, Watchlist, Job Postings, Matches, Applications, Application
        Packs and searches, and spending ledger entries from earlier months. This month's spending is kept, with no
        link to your Applications, so your Monthly cap still counts it. There's no hidden copy.
      </p>
      <p className="small muted">
        Some things are out of Job Copilot's reach: files you downloaded, what AI model providers already received, and
        your API keys. The report afterwards says what happens to each.
      </p>
      <p>
        <a href="/api/export" download>
          Download my Profile and Applications first
        </a>{" "}
        <span className="small muted">
          Your Profile, Applications and Application Packs as readable files, in one zip. Job Copilot can't import it
          back.
        </span>
      </p>
      <label className="check">
        <input type="checkbox" checked={includeEvalRuns} onChange={(event) => setIncludeEvalRuns(event.target.checked)} />
        Also delete Eval Runs. They hold only invented Eval Case data, so they stay unless you tick this.
      </label>
      <div>
        <label htmlFor="confirm-delete" className="field-label">
          Type DELETE to confirm
        </label>
        <div className="row">
          <input
            id="confirm-delete"
            className="input narrow-input"
            value={typed}
            onChange={(event) => setTyped(event.target.value)}
          />
          <button className="btn btn-danger" disabled={typed !== "DELETE"} onClick={deleteEverything}>
            Delete Everything
          </button>
        </div>
      </div>
      {error && <p role="alert">{error}</p>}
    </section>
  );
}

// What was deleted, and what lies out of Job Copilot's reach.
export function DeletionReportView({ report }: { report: DeletionReport }) {
  return (
    <section aria-labelledby="deleted-heading" className="card stack">
      <h2 id="deleted-heading">Everything is deleted</h2>
      <ul>
        {Object.entries(report.deleted).map(([what, count]) => (
          <li key={what}>
            {what}: {count} deleted
          </li>
        ))}
      </ul>
      {report.notes.map((note) => (
        <p key={note}>{note}</p>
      ))}
      <h3>What Job Copilot couldn't delete</h3>
      <ul>
        {report.not_deleted.map((item) => (
          <li key={item}>{item}</li>
        ))}
      </ul>
    </section>
  );
}

import { useState } from "react";
import { send } from "./api";
import type { CSSProperties } from "react";

export type DeletionReport = { deleted: Record<string, number>; not_deleted: string[]; notes: string[] };

const card: CSSProperties = { border: "1px solid #f0b8b2", borderRadius: 8, padding: 16, marginBottom: 12 };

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
    <div style={card}>
      <h2>Delete everything</h2>
      <p>
        This permanently deletes your Profile, Evidence, Watchlist, Job Postings, Matches, Applications, Application
        Packs, searches and spending ledger. There's no hidden copy.
      </p>
      <p style={{ fontSize: 13 }}>
        Some things are out of Job Copilot's reach: files you downloaded, what AI model providers already received, and
        your API keys. The report afterwards says what happens to each.
      </p>
      <p>
        <a href="/api/export" download>
          Download my Profile and Applications first
        </a>{" "}
        <span style={{ fontSize: 13 }}>
          Your Profile, Applications and Application Packs as readable files, in one zip. Job Copilot can't import it
          back.
        </span>
      </p>
      <p>
        <label>
          <input
            type="checkbox"
            checked={includeEvalRuns}
            onChange={(event) => setIncludeEvalRuns(event.target.checked)}
          />{" "}
          Also delete Eval Runs. They hold only invented Eval Case data, so they stay unless you tick this.
        </label>
      </p>
      <label htmlFor="confirm-delete">Type DELETE to confirm</label>{" "}
      <input id="confirm-delete" value={typed} onChange={(event) => setTyped(event.target.value)} />{" "}
      <button disabled={typed !== "DELETE"} onClick={deleteEverything}>
        Delete everything
      </button>
      {error && <p role="alert">{error}</p>}
    </div>
  );
}

export function DeletionReportView({ report }: { report: DeletionReport }) {
  return (
    <section>
      <h2>Everything is deleted</h2>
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

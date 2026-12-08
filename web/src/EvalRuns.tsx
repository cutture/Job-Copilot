import { useEffect, useState } from "react";
import type { CSSProperties } from "react";
import { load, send } from "./api";
import { dollars } from "./labels";
import { Recommendations } from "./Recommendations";

type EvalRunSummary = {
  id: number;
  started_at: string;
  finished_at: string | null;
  cost_usd: string | null;
  passed: number;
  failed: number;
  did_not_run: number;
  hard_failures: number;
  // Results of cases whose labels the owner hasn't checked yet.
  unchecked: number;
  // The step and model a Challenger run tried; absent for the person's own models.
  challenger_label?: string | null;
  challenger_name?: string | null;
};
type EvalCaseResult = {
  case_id: string;
  area: string;
  status: "passed" | "failed" | "did_not_run";
  hard_failure: boolean;
  labels_checked: boolean;
  reason: string;
  // Where to look first to fix a failure.
  fix_area: string | null;
  // The model each step used, both named for the person.
  models?: Record<string, string> | null;
};
type TrackedScore = {
  name: string;
  // A percentage, or null when no checked case counted towards it.
  value: number | null;
  target: string;
  // Null for a report-only score, or one with nothing to count.
  met: boolean | null;
};
type EvalRun = EvalRunSummary & { deepeval_version: string; results: EvalCaseResult[]; tracked_scores: TrackedScore[] };

const STATUS = { passed: "Passed", failed: "Failed", did_not_run: "Did not run" };
const cell: CSSProperties = { borderBottom: "1px solid #ddd", padding: "4px 8px", textAlign: "left", verticalAlign: "top" };


// A red banner while evals are failing, and a note while changed prompts are unchecked; they block nothing.
export function EvalBanner() {
  const [status, setStatus] = useState({ failing: false, unchecked_change: false });
  useEffect(() => {
    // Quiet when it can't be checked: the banner blocks nothing.
    load<{ failing: boolean; unchecked_change?: boolean }>("/api/evals/status", "We couldn't check the evals.").then(
      (result) => {
        if (result.ok)
          setStatus({ failing: result.data.failing === true, unchecked_change: result.data.unchecked_change === true });
      },
    );
  }, []);
  return (
    <>
      {status.failing && (
        <p role="alert" style={{ background: "#fdecea", color: "#8a1c12", border: "1px solid #f0b8b2", padding: "8px 12px" }}>
          Evals are failing. New Application Packs need extra care until a run passes. See Eval Runs for what failed.
        </p>
      )}
      {status.unchecked_change && (
        <p role="status" style={{ background: "#fff8e1", color: "#6d4c00", border: "1px solid #f0d78c", padding: "8px 12px" }}>
          Prompts or Verification rules changed. An Eval Run is checking them; until it passes, check your Application
          Packs closely.
        </p>
      )}
    </>
  );
}

// How often the person keeps a Claim without Evidence: a usage figure, never a pass or fail.
function KeptClaims() {
  const [counts, setCounts] = useState<{ kept: number; applications: number } | null>(null);
  useEffect(() => {
    load<{ kept: number; applications: number }>("/api/kept-claims", "We couldn't count kept Claims.").then(
      (result) => {
        if (result.ok) setCounts(result.data);
      },
    );
  }, []);
  if (!counts?.applications) return null;
  const perApplication = (counts.kept / counts.applications).toFixed(1);
  return (
    <p style={{ fontSize: 13 }}>
      <b>Kept Claims: {perApplication} per Application</b> ({counts.kept} kept across {counts.applications}{" "}
      {counts.applications === 1 ? "Application" : "Applications"}). It shows how often you keep a Claim without
      Evidence, from your real Applications; it has no pass or fail.
    </p>
  );
}

type EvalPlan = {
  running: boolean;
  // About what a run costs, from the last few; null before any finished.
  estimate_usd: string | null;
  cap_usd: string;
  spent_usd: string;
  // When the next run happens without Run evals now.
  next_run: string;
};

// Nothing runs on its own: a run starts with the first search of a day, or here.
// `loads` counts the page's loads, so the plan is read again whenever the runs are.
function RunEvalsNow({ loads, onStarted }: { loads: number; onStarted: () => void }) {
  const [plan, setPlan] = useState<EvalPlan | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    load<EvalPlan>("/api/eval-plan", "We couldn't load when the next Eval Run happens. Try refreshing the page.").then(
      (result) => (result.ok ? setPlan(result.data) : setError(result.message)),
    );
  }, [loads]);

  async function start() {
    setError("");
    const result = await send<EvalPlan>("POST", "/api/eval-runs/now", undefined, "We couldn't start an Eval Run. Try again.");
    if (!result.ok) {
      setError(result.message);
      return;
    }
    setPlan(result.data);
    onStarted();
  }

  if (!plan) return error ? <p style={{ fontSize: 13 }}>{error}</p> : null;
  return (
    <div style={{ fontSize: 13, margin: "8px 0" }}>
      <b>Next run:</b> {plan.next_run} Nothing runs on a day you don't use the app.{" "}
      <button disabled={plan.running} onClick={start}>
        {plan.running ? "A run is under way" : "Run evals now"}
      </button>{" "}
      {plan.estimate_usd
        ? `A run costs about ${dollars(plan.estimate_usd)}`
        : "The cost isn't known until the first run finishes"}
      , counted against the evals' own monthly cap of {dollars(plan.cap_usd, 2)} ({dollars(plan.spent_usd, 2)} spent so
      far).
      {error && <p role="alert">{error}</p>}
    </div>
  );
}

export function EvalRuns() {
  const [runs, setRuns] = useState<EvalRunSummary[] | null>(null);
  const [run, setRun] = useState<EvalRun | null>(null);
  const [error, setError] = useState("");
  const [loads, setLoads] = useState(0);

  function open(id: number) {
    load<EvalRun>(`/api/eval-runs/${id}`, "We couldn't load this Eval Run. Try again.").then((result) =>
      result.ok ? setRun(result.data) : setError(result.message),
    );
  }

  function loadRuns() {
    setLoads((n) => n + 1);
    load<EvalRunSummary[]>("/api/eval-runs", "We couldn't load the Eval Runs. Try refreshing the page.").then(
      (result) => {
        if (!result.ok) return setError(result.message);
        setRuns(result.data);
        if (result.data.length) open(result.data[0].id);
      },
    );
  }

  useEffect(loadRuns, []);

  if (error) return <p role="alert">{error}</p>;
  if (!runs) return <p>Loading Eval Runs…</p>;
  if (!runs.length)
    return (
      <section>
        <p>No Eval Runs yet. One runs with your first search on a day, or now.</p>
        <RunEvalsNow loads={loads} onStarted={loadRuns} />
      </section>
    );
  return (
    <section>
      <h2>Eval Runs</h2>
      <RunEvalsNow loads={loads} onStarted={loadRuns} />
      <Recommendations />
      <KeptClaims />
      <p style={{ fontSize: 13 }}>
        Every Eval Case runs on invented data. Results of cases whose labels you haven't checked aren't trusted yet,
        and don't turn on the warning.
      </p>
      <ul style={{ listStyle: "none", padding: 0 }}>
        {runs.map((summary) => (
          <li key={summary.id}>
            <button aria-pressed={run?.id === summary.id} onClick={() => open(summary.id)}>
              Run {summary.id} · {new Date(summary.started_at).toLocaleString()}
            </button>{" "}
            {summary.challenger_name && (
              <em>
                Challenger: {summary.challenger_name} for {summary.challenger_label} ·{" "}
              </em>
            )}
            {summary.finished_at === null && <>Running · </>}
            {summary.passed} passed, {summary.failed} failed, {summary.did_not_run} did not run
            {summary.hard_failures > 0 && <strong style={{ color: "#8a1c12" }}> · {summary.hard_failures} Hard Failures</strong>}
            {summary.cost_usd && <> · {dollars(summary.cost_usd)}</>}
          </li>
        ))}
      </ul>
      {run && (
        <>
          <h3>
            Run {run.id}, DeepEval {run.deepeval_version}
          </h3>
          {run.tracked_scores.length > 0 && (
            <table style={{ borderCollapse: "collapse", marginBottom: 12, fontSize: 13 }}>
              <caption style={{ textAlign: "left", fontWeight: "bold" }}>
                Tracked Scores. A missed target is worth a look; it isn't a Hard Failure.
              </caption>
              <thead>
                <tr>
                  {["Score", "This run", "Target", "Result"].map((heading) => (
                    <th key={heading} style={cell}>
                      {heading}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {run.tracked_scores.map((score) => (
                  <tr key={score.name}>
                    <td style={cell}>{score.name}</td>
                    <td style={cell}>{score.value === null ? "No checked cases yet: check its labels in evals/cases.json" : `${score.value}%`}</td>
                    <td style={cell}>{score.target}</td>
                    <td style={cell}>{score.met === null ? "" : score.met ? "Met" : "Missed"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {run.results.length === 0 ? (
            run.finished_at === null ? (
              <p>Running: no case has finished yet. Cases run after your own work, so this can take a while.</p>
            ) : (
              <p>No case results: the run stopped before any case finished. The next daily run tries again.</p>
            )
          ) : (
            <table style={{ borderCollapse: "collapse", width: "100%", fontSize: 13 }}>
              <thead>
                <tr>
                  {["Case", "Area", "Result", "Labels", "Reason", "Look first at", "Models"].map((heading) => (
                    <th key={heading} style={cell}>
                      {heading}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {run.results.map((result) => (
                  <tr key={result.case_id}>
                    <td style={cell}>{result.case_id}</td>
                    <td style={cell}>{result.area}</td>
                    <td style={cell}>{result.hard_failure ? "Hard Failure" : STATUS[result.status]}</td>
                    <td style={cell}>{result.labels_checked ? "Checked" : "Labels not checked"}</td>
                    <td style={cell}>{result.reason}</td>
                    <td style={cell}>{result.fix_area ?? ""}</td>
                    <td style={cell}>
                      {Object.entries(result.models ?? {})
                        .map(([step, model]) => `${step}: ${model}`)
                        .join("; ")}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </>
      )}
    </section>
  );
}

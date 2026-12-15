import { useEffect, useState } from "react";
import { useResource } from "./useResource";
import { PageHeader } from "./Frame";
import { CapBar } from "./Spending";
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

// A red banner while evals are failing, and a note while changed prompts are unchecked; they block nothing.
export function EvalBanner() {
  // Quiet when it can't be checked: the banner blocks nothing.
  const { data } = useResource<{ failing: boolean; unchecked_change?: boolean }>(
    "/api/evals/status",
    "We couldn't check the evals.",
  );
  const status = { failing: data?.failing === true, unchecked_change: data?.unchecked_change === true };
  return (
    <>
      {status.failing && (
        <p role="alert" className="banner banner-alert">
          Evals are failing. New Application Packs need extra care until a run passes. See Eval Runs for what failed.
        </p>
      )}
      {status.unchecked_change && (
        <p role="status" className="banner banner-warning">
          Prompts or Verification rules changed. Until an Eval Run passes on them, check your Application Packs closely.
        </p>
      )}
    </>
  );
}

// How often the person keeps a Claim without Evidence: a usage figure, never a pass or fail.
type KeptCounts = { kept: number; applications: number };

type EvalPlan = {
  running: boolean;
  // About what a run costs, from the last few; null before any finished.
  estimate_usd: string | null;
  cap_usd: string;
  spent_usd: string;
  // When the next run happens without Run evals now.
  next_run: string;
};

function HardFailures({ count }: { count: number }) {
  return (
    <span className="pill pill-red">
      {count} {count === 1 ? "Hard Failure" : "Hard Failures"}
    </span>
  );
}

// What a run's cases did, as a pill: Hard Failures first, since they turn on Extra care. It never
// says the run passed or failed: that verdict counts only cases with checked labels, and the list
// doesn't carry it.
function RunPill({ run }: { run: EvalRunSummary }) {
  if (run.finished_at === null) return <span className="pill pill-cyan">Running</span>;
  if (run.hard_failures > 0) return <HardFailures count={run.hard_failures} />;
  if (run.failed > 0) return <span className="pill pill-amber">{run.failed} failed</span>;
  if (run.did_not_run > 0) return <span className="pill pill-amber">{run.did_not_run} didn't run</span>;
  return <span className="pill pill-green">All passed</span>;
}

const CASE_PILLS = { passed: "pill pill-green", failed: "pill pill-amber", did_not_run: "pill" };

// The three cards over the history: the latest run, Kept Claims, and the Eval Runs cap.
// Kept Claims is null while it loads, and a message when it couldn't be counted.
function Summary({ latest, kept, plan }: { latest: EvalRunSummary; kept: KeptCounts | string | null; plan: EvalPlan | null }) {
  const total = latest.passed + latest.failed + latest.did_not_run;
  return (
    <section aria-label="Summary" className="stats">
      <div className="card">
        <p className="card-label">Latest run</p>
        <p className="stat-value mono">
          {latest.passed} of {total} passed
        </p>
        <p className="small muted">
          {new Date(latest.started_at).toLocaleDateString()} ·{" "}
          {latest.finished_at === null ? "Running" : latest.cost_usd ? dollars(latest.cost_usd) : "No cost recorded"}
        </p>
        {latest.hard_failures > 0 && <HardFailures count={latest.hard_failures} />}
      </div>
      <div className="card">
        <p className="card-label">Kept Claims</p>
        {typeof kept === "string" && <p className="small muted">{kept}</p>}
        {kept !== null && typeof kept !== "string" && (kept.applications ? (
          <>
            <p className="stat-value mono">{(kept.kept / kept.applications).toFixed(1)}</p>
            <p className="small muted">
              per Application: {kept.kept} kept across {kept.applications}{" "}
              {kept.applications === 1 ? "Application" : "Applications"}. It shows how often you keep a Claim without
              Evidence, from your real Applications; it has no pass or fail.
            </p>
          </>
        ) : (
          <>
            <p className="stat-value mono">—</p>
            <p className="small muted">No Applications yet.</p>
          </>
        ))}
      </div>
      {plan && (
        <div className="card">
          <p className="card-label">Eval Runs cap</p>
          <p className="stat-value mono">
            {dollars(plan.spent_usd, 2)} of {dollars(plan.cap_usd, 2)}
          </p>
          <CapBar spent={plan.spent_usd} cap={plan.cap_usd} />
          <NextRun plan={plan} />
        </div>
      )}
    </section>
  );
}

// When the next run happens without Run evals now.
function NextRun({ plan }: { plan: EvalPlan }) {
  return (
    <p className="small muted">
      <b>Next run:</b> {plan.next_run} Nothing runs on a day you don't use the app.
    </p>
  );
}

// The run's Tracked Scores and each case's result, under the history.
function RunDetail({ run }: { run: EvalRun }) {
  return (
    <section aria-labelledby="run-heading" className="card table-card stack">
      <h2 id="run-heading">
        Run {run.id}, DeepEval {run.deepeval_version}
      </h2>
      {run.tracked_scores.length > 0 && (
        <table className="table">
          <caption>Tracked Scores. A missed target is worth a look; it isn't a Hard Failure.</caption>
          <thead>
            <tr>
              {["Score", "This run", "Target", "Result"].map((heading) => (
                <th key={heading} scope="col">
                  {heading}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {run.tracked_scores.map((score) => (
              <tr key={score.name}>
                <th scope="row">{score.name}</th>
                <td>
                  {score.value === null ? "No checked cases yet: check its labels in evals/cases.json" : `${score.value}%`}
                </td>
                <td className="muted">{score.target}</td>
                <td>
                  {score.met !== null && (
                    <span className={score.met ? "pill pill-green" : "pill pill-amber"}>
                      {score.met ? "Met" : "Missed"}
                    </span>
                  )}
                </td>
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
        <table className="table">
          <caption>Case results</caption>
          <thead>
            <tr>
              {["Case", "Area", "Result", "Labels", "Reason", "Look first at", "Models"].map((heading) => (
                <th key={heading} scope="col">
                  {heading}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {run.results.map((result) => (
              <tr key={result.case_id}>
                <th scope="row" className="mono">
                  {result.case_id}
                </th>
                <td>{result.area}</td>
                <td>
                  {result.hard_failure ? (
                    <span className="pill pill-red">Hard Failure</span>
                  ) : (
                    <span className={CASE_PILLS[result.status]}>{STATUS[result.status]}</span>
                  )}
                </td>
                <td className="muted">{result.labels_checked ? "Checked" : "Labels not checked"}</td>
                <td>{result.reason}</td>
                <td>{result.fix_area ?? ""}</td>
                <td className="small">
                  {Object.entries(result.models ?? {})
                    .map(([step, model]) => `${step}: ${model}`)
                    .join("; ")}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

// Nothing runs on its own: a run starts with the first search of a day, or from this screen's header.
export function EvalRuns() {
  const {
    data: runs,
    error: listError,
    reload: reloadRuns,
  } = useResource<EvalRunSummary[]>("/api/eval-runs", "We couldn't load the Eval Runs. Try refreshing the page.");
  // The run shown: the latest when the list loads, until another is picked.
  const [openId, setOpenId] = useState<number | null>(null);
  const {
    data: run,
    error: runError,
    reload: reloadRun,
  } = useResource<EvalRun>(openId === null ? null : `/api/eval-runs/${openId}`, "We couldn't load this Eval Run. Try again.");
  useEffect(() => {
    if (openId === null && runs?.length) setOpenId(runs[0].id);
  }, [openId, runs]);
  const error = listError || runError;
  // A start answers with the plan as it stands, so it's read from here only once.
  const {
    data: plan,
    error: planError,
    change: changePlan,
  } = useResource<EvalPlan>("/api/eval-plan", "We couldn't load when the next Eval Run happens. Try refreshing the page.");
  const counted = useResource<KeptCounts>(
    "/api/kept-claims",
    "We couldn't count kept Claims. Refresh the page, or try again later.",
  );
  const kept = counted.data ?? (counted.error || null);

  // Picking the run already open fetches it again, as it may have moved on.
  const open = (id: number) => (id === openId ? reloadRun() : setOpenId(id));

  async function start() {
    if (!(await changePlan("POST", "/api/eval-runs/now", undefined, "We couldn't start an Eval Run. Try again."))) return;
    const latest = await reloadRuns();
    if (latest?.length) open(latest[0].id);
  }

  const header = (
    <PageHeader
      view="evals"
      actions={
        <div className="run-now">
          {plan && (
            <>
              <button className="btn btn-primary" disabled={plan.running} onClick={start}>
                {plan.running ? "A run is under way" : "Run evals now"}
              </button>
              <p className="small muted">
                {plan.estimate_usd
                  ? `A run costs about ${dollars(plan.estimate_usd)}`
                  : "The cost isn't known until the first run finishes"}
                , counted against the Eval Runs cap of {dollars(plan.cap_usd, 2)} ({dollars(plan.spent_usd, 2)}{" "}
                spent so far).
              </p>
            </>
          )}
          {planError && (plan ? <p role="alert">{planError}</p> : <p className="small muted">{planError}</p>)}
        </div>
      }
    />
  );

  if (error)
    return (
      <>
        {header}
        <p role="alert">{error}</p>
      </>
    );
  if (!runs)
    return (
      <>
        {header}
        <p className="muted">Loading Eval Runs…</p>
      </>
    );
  if (!runs.length)
    return (
      <>
        {header}
        <section className="card stack">
          <p>No Eval Runs yet. One runs with your first search on a day, or now.</p>
          {plan && <NextRun plan={plan} />}
        </section>
      </>
    );
  return (
    <>
      {header}
      <div className="stack">
        <Summary latest={runs[0]} kept={kept} plan={plan} />
        <Recommendations />
        <section aria-labelledby="history-heading" className="card table-card">
          <h2 id="history-heading">Run History</h2>
          <p className="small muted">
            Every Eval Case runs on invented data. Results of cases whose labels you haven't checked aren't trusted yet,
            and don't turn on the warning.
          </p>
          <table className="table" aria-labelledby="history-heading">
            <thead>
              <tr>
                {["Run", "Time", "Models", "Result", "Cost"].map((heading) => (
                  <th key={heading} scope="col" className={heading === "Cost" ? "num" : undefined}>
                    {heading}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {runs.map((summary) => (
                // The run's button is the way in by keyboard; a click anywhere else on the row opens it too.
                <tr
                  key={summary.id}
                  className={run?.id === summary.id ? "clickable selected" : "clickable"}
                  onClick={() => open(summary.id)}
                >
                  <th scope="row">
                    <button
                      className="link-button"
                      aria-pressed={run?.id === summary.id}
                      onClick={(event) => {
                        // The row would open it a second time.
                        event.stopPropagation();
                        open(summary.id);
                      }}
                    >
                      Run {summary.id}
                    </button>
                  </th>
                  <td className="muted">{new Date(summary.started_at).toLocaleString()}</td>
                  <td>
                    {summary.challenger_name ? (
                      <>
                        Challenger: {summary.challenger_name} for {summary.challenger_label}
                      </>
                    ) : (
                      <span className="muted">Models in use</span>
                    )}
                  </td>
                  <td>
                    <span className="row">
                      <RunPill run={summary} />
                      <span className="small muted">
                        {summary.passed} passed, {summary.failed} failed, {summary.did_not_run} did not run
                      </span>
                    </span>
                  </td>
                  <td className="num">{summary.cost_usd ? dollars(summary.cost_usd) : "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
        {run && <RunDetail run={run} />}
      </div>
    </>
  );
}

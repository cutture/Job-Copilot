import { useEffect, useId, useState } from "react";
import { load, send } from "./api";

type ScoreComparison = { score: string; challenger: number; current: number };
type ModelRecommendation = {
  step: string;
  label: string;
  model: string;
  model_name: string;
  current_name: string;
  runs: number[];
  compared: ScoreComparison[];
  // Last month's total spending, with this step repriced at the Challenger's rates.
  projected_monthly_usd: string;
};
type StepModel = { step: string; label: string; model_name: string; approved: boolean };

// A Challenger that did better than the current model; nothing changes until it's approved.
export function Recommendations() {
  const [found, setFound] = useState<ModelRecommendation[]>([]);
  const [done, setDone] = useState("");
  const heading = useId();

  useEffect(() => {
    load<ModelRecommendation[]>(
      "/api/model-recommendations",
      "We couldn't check for model recommendations. Try refreshing the page.",
    ).then((result) => (result.ok ? setFound(result.data) : setDone(result.message)));
  }, []);

  async function decide(recommendation: ModelRecommendation, approve: boolean) {
    const result = await send(
      "POST",
      `/api/model-recommendations/${approve ? "approve" : "dismiss"}`,
      { step: recommendation.step, model: recommendation.model },
      "We couldn't save that. Refresh the page and try again.",
    );
    if (!result.ok) {
      setDone(result.message);
      return;
    }
    setFound(found.filter((r) => r !== recommendation));
    setDone(
      approve
        ? "Approved. An Eval Run on the new model has started; you can switch back on the Settings page."
        : "Dismissed. It shows again only if a newer Challenger run still does better.",
    );
  }

  if (!found.length && !done) return null;
  return (
    <section aria-labelledby={heading} className="card stack recommendations">
      <h2 id={heading}>Model recommendations</h2>
      {found.map((recommendation) => (
        <div key={`${recommendation.step} ${recommendation.model}`} className="recommendation">
          <p>
            {recommendation.model_name} did better than {recommendation.current_name} at {recommendation.label} in
            its last {recommendation.runs.length} Challenger runs, with no Hard Failures. With it, last month's
            spending would have come to ${Number(recommendation.projected_monthly_usd).toFixed(2)} in all.
          </p>
          <ul className="small">
            {recommendation.compared.map((e) => (
              <li key={e.score}>
                {e.score}: {Math.round(e.challenger)}% against {Math.round(e.current)}%
              </li>
            ))}
          </ul>
          <div className="row">
            <button className="btn btn-primary btn-small" onClick={() => decide(recommendation, true)}>
              Approve
            </button>
            <button className="btn btn-small" onClick={() => decide(recommendation, false)}>
              Dismiss
            </button>
          </div>
        </div>
      ))}
      {done && <p role="status">{done}</p>}
    </section>
  );
}

// Each step's model, as tiles on the Settings page, with a way back to the default.
export function StepModels() {
  const [steps, setSteps] = useState<StepModel[] | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    load<StepModel[]>("/api/step-models", "We couldn't load each step's model. Try refreshing the page.").then(
      (result) => (result.ok ? setSteps(result.data) : setError(result.message)),
    );
  }, []);

  async function switchBack(step: StepModel) {
    const result = await send<StepModel[]>(
      "DELETE",
      `/api/step-models/${step.step}`,
      undefined,
      "We couldn't switch that back. Try again.",
    );
    if (result.ok) setSteps(result.data);
    else setError(result.message);
  }

  if (error) return <p role="alert">{error}</p>;
  if (!steps) return null;
  return (
    <ul className="step-models">
      {steps.map((step) => (
        <li key={step.step} className="step-model">
          <span className="card-label">{step.label}</span>
          <b>{step.model_name}</b>
          {step.approved && (
            <>
              <span className="small muted">Which you approved</span>
              <button className="btn btn-small" onClick={() => switchBack(step)}>
                Switch {step.label} back
              </button>
            </>
          )}
        </li>
      ))}
    </ul>
  );
}

import { useEffect, useState } from "react";
import { load, send } from "./api";
import { dollars } from "./labels";

type SpendingData = {
  spent_usd: string;
  // Part of spent_usd, from Eval Runs.
  evals_usd: string;
  cap_usd: string;
  // Evals stop at their own cap first, inside yours.
  eval_cap_usd: string | null;
  level: "ok" | "warning" | "reached";
  warning: string | null;
  months: { month: string; spent_usd: string; evals_usd: string }[];
};

const money = (amount: string) => dollars(amount, 2);

const loadSpending = () =>
  load<SpendingData>("/api/spending", "We couldn't load your spending. Try refreshing the page.");

// How much of a cap is spent, as a bar; the figures themselves are always in the text beside it.
export function CapBar({ spent, cap, level = "ok" }: { spent: string; cap: string; level?: SpendingData["level"] }) {
  // A cap of $0 would divide by zero, so it shows as empty.
  const share = Number(cap) > 0 ? Math.min(100, Math.round((100 * Number(spent)) / Number(cap))) : 0;
  return (
    <div className={level === "ok" ? "bar" : `bar bar-${level}`} aria-hidden="true">
      <span style={{ width: `${share}%` }} />
    </div>
  );
}

// A warning at 80% of the monthly cap, and an alert once it's reached.
export function SpendingBanner() {
  const [spending, setSpending] = useState<SpendingData | null>(null);
  useEffect(() => {
    loadSpending().then((result) => {
      if (result.ok) setSpending(result.data);
    });
  }, []);
  if (!spending?.warning) return null;
  const reached = spending.level === "reached";
  return (
    <p role={reached ? "alert" : "status"} className={`banner ${reached ? "banner-alert" : "banner-warning"}`}>
      {spending.warning}
    </p>
  );
}

// The Settings page's Spending card: this month against the cap, the cap itself, and each month.
export function Spending() {
  const [spending, setSpending] = useState<SpendingData | null>(null);
  const [cap, setCap] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    loadSpending().then((result) => {
      if (!result.ok) return setError(result.message);
      setSpending(result.data);
      setCap(Number(result.data.cap_usd).toString());
    });
  }, []);

  async function saveCap() {
    setError("");
    const result = await send<SpendingData>(
      "PUT",
      "/api/spending/cap",
      { monthly_cap_usd: Number(cap) },
      "Set a cap between $0.01 and $1,000, then save it again.",
    );
    if (!result.ok) {
      setError(
        result.status === null ? "We couldn't reach Job Copilot. Check it's running, then save the cap again." : result.message,
      );
      return;
    }
    setSpending(result.data);
  }

  if (error && !spending) return <p role="alert">{error}</p>;
  if (!spending) return <p className="muted">Loading your spending…</p>;
  return (
    <section aria-labelledby="spending-heading" className="card stack settings-card">
      <h2 id="spending-heading">Spending</h2>
      <p>
        This month: {money(spending.spent_usd)} of your {money(spending.cap_usd)} monthly cap, across every paid AI
        call whichever provider it went to.
      </p>
      <CapBar spent={spending.spent_usd} cap={spending.cap_usd} level={spending.level} />
      {spending.eval_cap_usd && (
        <p className="small muted">
          {money(spending.evals_usd)} of it from Eval Runs. They stop at their own {money(spending.eval_cap_usd)}, or at
          your cap if that comes first. Changing your cap doesn't change theirs.
        </p>
      )}
      <div>
        <label htmlFor="cap" className="field-label">
          Monthly cap, in US dollars
        </label>
        <div className="row">
          <input
            id="cap"
            className="input narrow-input"
            type="number"
            min="0.01"
            max="1000"
            step="0.01"
            value={cap}
            onChange={(e) => setCap(e.target.value)}
          />
          <button className="btn" onClick={saveCap}>
            Save cap
          </button>
        </div>
      </div>
      {error && <p role="alert">{error}</p>}
      <table className="table">
        <thead>
          <tr>
            {["Month", "Spent", "Of which Eval Runs"].map((heading) => (
              <th key={heading} scope="col" className={heading === "Month" ? undefined : "num"}>
                {heading}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {spending.months.map((month) => (
            <tr key={month.month}>
              <td>
                {new Date(month.month).toLocaleDateString("en-GB", { month: "long", year: "numeric", timeZone: "UTC" })}
              </td>
              <td className="num">{money(month.spent_usd)}</td>
              <td className="num">{money(month.evals_usd)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="small muted">Each month starts again from $0 on the 1st, in UTC.</p>
    </section>
  );
}

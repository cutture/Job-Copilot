import { useEffect, useState } from "react";
import type { CSSProperties } from "react";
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
const cell: CSSProperties = { borderBottom: "1px solid #ddd", padding: "4px 8px", textAlign: "left" };

const loadSpending = () =>
  load<SpendingData>("/api/spending", "We couldn't load your spending. Try refreshing the page.");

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
    <p
      role={reached ? "alert" : "status"}
      style={{
        background: reached ? "#fdecea" : "#fff8e1",
        color: reached ? "#8a1c12" : "#6b4e00",
        border: `1px solid ${reached ? "#f0b8b2" : "#f3d98b"}`,
        padding: "8px 12px",
      }}
    >
      {spending.warning}
    </p>
  );
}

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
  if (!spending) return <p>Loading your spending…</p>;
  return (
    <section>
      <h2>Settings</h2>
      <h3>Spending</h3>
      <p>
        This month: {money(spending.spent_usd)} of your {money(spending.cap_usd)} monthly cap, across every paid AI
        call whichever provider it went to.
      </p>
      {spending.eval_cap_usd && (
        <p style={{ fontSize: 13 }}>
          {money(spending.evals_usd)} of it from Eval Runs. They stop at their own {money(spending.eval_cap_usd)}, or at
          your cap if that comes first. Changing your cap doesn't change theirs.
        </p>
      )}
      <label htmlFor="cap">Monthly cap, in US dollars</label>{" "}
      <input id="cap" type="number" min="0.01" max="1000" step="0.01" value={cap} onChange={(e) => setCap(e.target.value)} />{" "}
      <button onClick={saveCap}>Save cap</button>
      {error && <p role="alert">{error}</p>}
      <table style={{ borderCollapse: "collapse", marginTop: 12, fontSize: 13 }}>
        <thead>
          <tr>
            {["Month", "Spent", "Of which Eval Runs"].map((heading) => (
              <th key={heading} style={cell}>
                {heading}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {spending.months.map((month) => (
            <tr key={month.month}>
              <td style={cell}>
                {new Date(month.month).toLocaleDateString("en-GB", { month: "long", year: "numeric", timeZone: "UTC" })}
              </td>
              <td style={cell}>{money(month.spent_usd)}</td>
              <td style={cell}>{money(month.evals_usd)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p style={{ fontSize: 13 }}>Each month starts again from $0 on the 1st, in UTC.</p>
    </section>
  );
}

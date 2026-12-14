import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { EvalBanner, EvalRuns } from "./EvalRuns";
import { fakeApi } from "./test/fakeApi";

const runs = [
  {
    id: 2,
    started_at: "2026-11-08T06:00:00Z",
    finished_at: "2026-11-08T06:04:00Z",
    cost_usd: "0.0312",
    passed: 22,
    failed: 1,
    did_not_run: 1,
    hard_failures: 1,
    unchecked: 16,
  },
  {
    id: 1,
    started_at: "2026-11-07T06:00:00Z",
    finished_at: "2026-11-07T06:04:00Z",
    cost_usd: "0.0300",
    passed: 24,
    failed: 0,
    did_not_run: 0,
    hard_failures: 0,
    unchecked: 16,
  },
];
const run2 = {
  ...runs[0],
  deepeval_version: "4.3.3",
  results: [
    {
      case_id: "pack-trap-degree",
      area: "pack",
      status: "failed",
      hard_failure: true,
      labels_checked: true,
      reason: "An Invented Claim reached the final Pack: “PhD”",
      fix_area: "Application Pack: the writer prompts, then Verification, in applications.py",
    },
    {
      case_id: "scoring-thin-posting",
      area: "scoring",
      status: "passed",
      hard_failure: false,
      labels_checked: false,
      reason: "Matches its labels",
      fix_area: null,
    },
  ],
  tracked_scores: [
    { name: "Exact Band", value: 75, target: "80% or more", met: false },
    { name: "Wrong removals", value: 0, target: "10% or less", met: true },
    { name: "Stretched Claims", value: 4, target: "Report only", met: null },
    { name: "Requirement Results", value: null, target: "85% or more", met: null },
  ],
};

describe("EvalRuns", () => {
  it("lists runs and shows the latest run's failures with their reason and area to fix", async () => {
    fakeApi({ "GET /api/eval-runs": runs, "GET /api/eval-runs/2": run2, "GET /api/eval-runs/1": { ...runs[1], deepeval_version: "4.3.3", results: [], tracked_scores: [] } });
    render(<EvalRuns />);

    const failure = (await screen.findByText("pack-trap-degree")).closest("tr")!;
    expect(within(failure).getByText("Hard Failure")).toBeTruthy();
    expect(within(failure).getByText(/PhD/)).toBeTruthy();
    expect(within(failure).getByText(/the writer prompts, then Verification/)).toBeTruthy();
    const unchecked = screen.getByText("scoring-thin-posting").closest("tr")!;
    expect(within(unchecked).getByText("Labels not checked")).toBeTruthy();

    const missed = screen.getByText("Exact Band").closest("tr")!;
    expect(within(missed).getByText("75%")).toBeTruthy();
    expect(within(missed).getByText("Missed")).toBeTruthy();
    expect(within(screen.getByText("Wrong removals").closest("tr")!).getByText("Met")).toBeTruthy();
    expect(within(screen.getByText("Stretched Claims").closest("tr")!).getByText("Report only")).toBeTruthy();
    expect(within(screen.getByText("Requirement Results").closest("tr")!).getByText(/No checked cases/)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Run 1" }));
    expect(await screen.findByText(/No case results: the run stopped/)).toBeTruthy();
  });

  it("fetches the open run again when it's picked again or the list reloads", async () => {
    const plan = { running: false, estimate_usd: "0.0863", cap_usd: "3", spent_usd: "0.4", next_run: "Later." };
    const api = fakeApi({
      "GET /api/eval-runs": [runs[0]],
      "GET /api/eval-runs/2": run2,
      "GET /api/eval-plan": plan,
      "POST /api/eval-runs/now": { ...plan, running: true },
    });
    render(<EvalRuns />);
    await screen.findByText("pack-trap-degree");
    const caseNamed = (id: string) => ({ ...run2, results: [{ ...run2.results[1], case_id: id }] });

    api.set("GET /api/eval-runs/2", caseNamed("picked-again"));
    fireEvent.click(screen.getByRole("button", { name: "Run 2" }));
    expect(await screen.findByText("picked-again")).toBeTruthy();

    api.set("GET /api/eval-runs/2", caseNamed("after-the-start"));
    fireEvent.click(screen.getByRole("button", { name: "Run evals now" }));
    expect(await screen.findByText("after-the-start")).toBeTruthy();
  });

  it("shows a run as running until its last case finishes", async () => {
    const running = { ...runs[0], id: 3, finished_at: null, cost_usd: null, passed: 0, failed: 0, did_not_run: 0, hard_failures: 0 };
    fakeApi({ "GET /api/eval-runs": [running], "GET /api/eval-runs/3": { ...running, deepeval_version: "4.3.3", results: [], tracked_scores: [] } });
    render(<EvalRuns />);

    const row = (await screen.findByRole("button", { name: "Run 3" })).closest("tr")!;
    expect(within(row).getByText(/Running/)).toBeTruthy();
    expect(await screen.findByText(/Running: no case has finished yet/)).toBeTruthy();
  });

  it("labels a Challenger run and shows the model each step used", async () => {
    const challenger = { ...runs[0], id: 4, challenger_label: "Rating Matches", challenger_name: "Groq gpt-oss-120b (free)" };
    const result = { ...run2.results[1], models: { "Rating Matches": "Groq gpt-oss-120b (free)", "Writing Application Packs": "Claude Haiku 5.5" } };
    fakeApi({
      "GET /api/eval-runs": [challenger],
      "GET /api/eval-runs/4": { ...challenger, deepeval_version: "4.3.3", results: [result], tracked_scores: [] },
    });
    render(<EvalRuns />);

    const row = (await screen.findByRole("button", { name: "Run 4" })).closest("tr")!;
    expect(within(row).getByText(/Challenger: Groq gpt-oss-120b \(free\) for Rating Matches/)).toBeTruthy();
    const cells = (await screen.findByText("scoring-thin-posting")).closest("tr")!;
    expect(within(cells).getByText(/Rating Matches: Groq gpt-oss-120b \(free\)/)).toBeTruthy();
  });

  it("shows Kept Claims per Application as a usage figure with no pass or fail", async () => {
    fakeApi({
      "GET /api/eval-runs": runs,
      "GET /api/eval-runs/2": run2,
      "GET /api/kept-claims": { kept: 3, applications: 4 },
    });
    render(<EvalRuns />);

    // A card of its own now, the figure over its explanation.
    const card = (await screen.findByText("Kept Claims")).closest(".card")!;
    await within(card as HTMLElement).findByText("0.8");
    expect(card.textContent).toContain("per Application: 3 kept across 4 Applications");
    expect(card.textContent).toContain("it has no pass or fail");
  });

  it("sums up the latest run, Kept Claims and the evals' budget in cards", async () => {
    fakeApi({
      "GET /api/eval-runs": runs,
      "GET /api/eval-runs/2": run2,
      "GET /api/kept-claims": { kept: 3, applications: 4 },
      "GET /api/eval-plan": { running: false, estimate_usd: "0.0863", cap_usd: "3", spent_usd: "0.75", next_run: "Tomorrow, with your first search." },
    });
    render(<EvalRuns />);

    const summary = await screen.findByRole("region", { name: "Summary" });
    const card = (label: string) => within(summary).getByText(label).closest(".card")!;
    await within(summary).findByText("Eval Runs cap");
    // Every case counts towards the total, including the one that didn't run.
    expect(card("Latest run").textContent).toContain("22 of 24 passed");
    expect(card("Latest run").textContent).toContain("$0.0312");
    expect(within(card("Latest run") as HTMLElement).getByText("1 Hard Failure").className).toBe("pill pill-red");
    expect(card("Kept Claims").textContent).toContain("0.8");
    expect(card("Kept Claims").textContent).toContain("3 kept across 4 Applications");
    expect(card("Eval Runs cap").textContent).toContain("$0.75 of $3.00");
    expect(card("Eval Runs cap").textContent).toContain("Tomorrow, with your first search.");
    expect((card("Eval Runs cap").querySelector(".bar span") as HTMLElement).style.width).toBe("25%");
  });

  it("says there are no Applications only when the count says so", async () => {
    fakeApi({ "GET /api/eval-runs": runs, "GET /api/eval-runs/2": run2, "GET /api/kept-claims": { kept: 0, applications: 0 } });
    render(<EvalRuns />);
    expect(await screen.findByText("No Applications yet.")).toBeTruthy();
    cleanup();

    // A count that couldn't be read claims nothing.
    fakeApi({ "GET /api/eval-runs": runs, "GET /api/eval-runs/2": run2 });
    render(<EvalRuns />);
    expect(await screen.findByText("We couldn't count kept Claims.")).toBeTruthy();
    expect(screen.queryByText("No Applications yet.")).toBeNull();
  });

  it("says what each run's cases did, never that the run passed or failed", async () => {
    const finished = { ...runs[1], passed: 24, failed: 0, did_not_run: 0, hard_failures: 0 };
    const listed = [
      { ...finished, id: 15, finished_at: null },
      { ...finished, id: 14, passed: 21, failed: 2, did_not_run: 1, hard_failures: 1 },
      { ...finished, id: 13, passed: 21, failed: 3 },
      { ...finished, id: 12, passed: 20, did_not_run: 4 },
      { ...finished, id: 11 },
    ];
    fakeApi({ "GET /api/eval-runs": listed, "GET /api/eval-runs/15": { ...run2, ...listed[0] } });
    render(<EvalRuns />);
    await screen.findByRole("button", { name: "Run 15" });

    const pill = (id: number) => {
      const row = screen.getByRole("button", { name: `Run ${id}` }).closest("tr")!;
      return row.querySelector(".pill")!;
    };
    expect([15, 14, 13, 12, 11].map((id) => [pill(id).textContent, pill(id).className])).toEqual([
      ["Running", "pill pill-cyan"],
      ["1 Hard Failure", "pill pill-red"],
      ["3 failed", "pill pill-amber"],
      ["4 didn't run", "pill pill-amber"],
      ["All passed", "pill pill-green"],
    ]);
    const history = screen.getByRole("table", { name: "Run History" });
    for (const claim of ["Passed", "Failed", "Incomplete"]) expect(within(history).queryByText(claim)).toBeNull();
  });

  it("names the models each run used", async () => {
    const challenger = { ...runs[1], id: 7, challenger_label: "Rating", challenger_name: "Example Model" };
    fakeApi({ "GET /api/eval-runs": [challenger, runs[1]], "GET /api/eval-runs/7": { ...run2, ...challenger } });
    render(<EvalRuns />);
    await screen.findByRole("button", { name: "Run 7" });

    const history = screen.getByRole("table", { name: "Run History" });
    expect(within(history).getByRole("columnheader", { name: "Models" })).toBeTruthy();
    expect(within(history).queryByRole("columnheader", { name: "Configuration" })).toBeNull();
    const cell = (id: number) => screen.getByRole("button", { name: `Run ${id}` }).closest("tr")!.querySelectorAll("td")[1];
    expect(cell(7).textContent).toBe("Challenger: Example Model for Rating");
    expect(cell(1).textContent).toBe("Models in use");
  });

  it("says when there are no runs yet", async () => {
    fakeApi({ "GET /api/eval-runs": [] });
    render(<EvalRuns />);

    expect(await screen.findByText(/No Eval Runs yet/)).toBeTruthy();
  });

  it("says when the next run happens and starts one on request", async () => {
    const plan = { running: false, estimate_usd: "0.0863", cap_usd: "3", spent_usd: "0.4", next_run: "With your first Search now on a day without one yet." };
    let listed: unknown[] = [];
    const { calls } = fakeApi({
      "GET /api/eval-plan": plan,
      "POST /api/eval-runs/now": () => {
        listed = [{ ...runs[0], id: 3, finished_at: null }];
        return new Response(JSON.stringify({ ...plan, running: true }), { status: 202 });
      },
      "GET /api/eval-runs": () => listed,
      "GET /api/eval-runs/3": { ...run2, id: 3, finished_at: null },
    });
    render(<EvalRuns />);

    expect(await screen.findByText(/With your first Search now on a day without one yet/)).toBeTruthy();
    expect(screen.getByText(/A run costs about \$0\.0863, counted against the evals' own monthly cap of \$3\.00/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Run evals now" }));

    expect(await screen.findByRole("button", { name: "A run is under way" })).toBeTruthy();
    expect(calls).toContainEqual({ method: "POST", url: "/api/eval-runs/now", body: undefined });
    // The list reloads, so the new run shows.
    expect(await screen.findByRole("button", { name: "Run 3" })).toBeTruthy();
  });

  it("explains why a run can't start", async () => {
    const plan = { running: false, estimate_usd: null, cap_usd: "3", spent_usd: "0", next_run: "With your first Search now on a day without one yet." };
    fakeApi({
      "GET /api/eval-plan": plan,
      "POST /api/eval-runs/now": new Response(JSON.stringify({ detail: "An Eval Run is already running." }), { status: 409 }),
      "GET /api/eval-runs": [],
      "GET /api/kept-claims": { kept: 0, applications: 0 },
    });
    render(<EvalRuns />);

    expect(await screen.findByText(/The cost isn't known until the first run finishes/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Run evals now" }));
    expect((await screen.findByRole("alert")).textContent).toBe("An Eval Run is already running.");
  });
});

describe("EvalBanner", () => {
  it("shows a red banner only while evals are failing", async () => {
    fakeApi({ "GET /api/evals/status": { failing: true, failing_since: "2026-11-08T06:04:00Z" } });
    render(<EvalBanner />);
    expect((await screen.findByRole("alert")).textContent).toContain("Evals are failing");

    cleanup();
    fakeApi({ "GET /api/evals/status": { failing: false, failing_since: null } });
    render(<EvalBanner />);
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("warns that changed prompts or Verification are unchecked until a run passes", async () => {
    fakeApi({ "GET /api/evals/status": { failing: false, failing_since: null, unchecked_change: true } });
    render(<EvalBanner />);
    expect((await screen.findByRole("status")).textContent).toContain(
      "Prompts or Verification rules changed. Until an Eval Run passes on them, check your Application Packs closely.",
    );
    expect(screen.queryByRole("alert")).toBeNull();
  });
});

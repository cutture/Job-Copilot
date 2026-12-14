import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { Recommendations, StepModels } from "./Recommendations";
import { fakeApi } from "./test/fakeApi";

const groq = "groq/openai/gpt-oss-120b";
const recommendation = {
  step: "rating",
  label: "Rating Matches",
  model: groq,
  model_name: "Groq gpt-oss-120b (free)",
  current_name: "Claude Haiku 5.5",
  runs: [7, 5, 3],
  compared: [{ score: "Exact Band", challenger: 100, current: 75 }],
  projected_monthly_usd: "4.2",
};
const steps = [
  { step: "rating", label: "Rating Matches", model_name: "Groq gpt-oss-120b (free)", approved: true },
  { step: "pack", label: "Writing Application Packs", model_name: "Claude Haiku 5.5", approved: false },
];

describe("Recommendations", () => {
  it("shows a qualifying Challenger with its evidence and approves it", async () => {
    const { calls } = fakeApi({
      "GET /api/model-recommendations": [recommendation],
      "POST /api/model-recommendations/approve": steps,
    });
    render(<Recommendations />);

    expect(await screen.findByText(/Groq gpt-oss-120b \(free\) did better than Claude Haiku 5.5 at Rating Matches/)).toBeTruthy();
    expect(screen.getByText(/Exact Band: 100% against 75%/)).toBeTruthy();
    expect(screen.getByText(/would have come to \$4\.20 in all/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Approve" }));

    expect(await screen.findByText(/Approved\. An Eval Run on the new model has started/)).toBeTruthy();
    expect(calls.at(-1)).toEqual({
      method: "POST",
      url: "/api/model-recommendations/approve",
      body: { step: "rating", model: groq },
    });
  });

  it("dismisses a recommendation", async () => {
    fakeApi({ "GET /api/model-recommendations": [recommendation], "POST /api/model-recommendations/dismiss": [] });
    render(<Recommendations />);

    fireEvent.click(await screen.findByRole("button", { name: "Dismiss" }));

    await screen.findByText(/Dismissed/);
    expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
  });

  it("says when recommendations can't be loaded", async () => {
    fakeApi({});
    render(<Recommendations />);

    expect(await screen.findByText(/couldn't check for model recommendations/)).toBeTruthy();
  });

  it("shows nothing when no Challenger qualifies", async () => {
    fakeApi({ "GET /api/model-recommendations": [] });
    const { container } = render(<Recommendations />);

    await Promise.resolve();
    expect(container.textContent).toBe("");
  });
});

describe("StepModels", () => {
  it("shows each step's model and switches an approved one back", async () => {
    const { calls } = fakeApi({
      "GET /api/step-models": steps,
      "DELETE /api/step-models/rating": [{ ...steps[0], model_name: "Claude Haiku 5.5", approved: false }, steps[1]],
    });
    render(<StepModels />);

    // Each step is a tile: its name, its model, and whether you approved it.
    const tile = (step: string) => screen.getByText(step).closest("li")!.textContent;
    await screen.findByText("Rating Matches");
    expect(tile("Rating Matches")).toBe("Rating MatchesGroq gpt-oss-120b (free)Which you approvedSwitch Rating Matches back");
    expect(tile("Writing Application Packs")).toBe("Writing Application PacksClaude Haiku 5.5");
    fireEvent.click(screen.getByRole("button", { name: "Switch Rating Matches back" }));

    await vi.waitFor(() => expect(tile("Rating Matches")).toBe("Rating MatchesClaude Haiku 5.5"));
    expect(calls.at(-1)?.method).toBe("DELETE");
  });
});

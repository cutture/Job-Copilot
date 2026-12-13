import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Applications } from "./Applications";

const row = {
  employer: null,
  source: "Manual Source",
  submitted_at: null,
  outcome: null,
  cost_usd: "0.0061",
};

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("Applications", () => {
  it("shows each Application's Job Posting, Source, status, Outcome, Submitted time and cost", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        new Response(
          JSON.stringify([
            {
              ...row,
              id: "a",
              title: "Applied AI Engineer",
              status: "ready",
              deletes_on: new Date(Date.now() + 2 * 86_400_000).toISOString().slice(0, 10),
            },
            {
              ...row,
              id: "b",
              title: "ML Engineer",
              employer: "Northwind Labs",
              source: "Greenhouse",
              status: "submitted",
              submitted_at: "2026-11-04T10:00:00Z",
              outcome: "no_response",
              own_resume: true,
            },
          ]),
        ),
      ),
    );
    const onOpen = vi.fn();
    render(<Applications onOpen={onOpen} onBrowse={() => {}} />);

    const opened = await screen.findByRole("button", { name: "ML Engineer, Northwind Labs" });
    const rows = screen.getAllByRole("row").map((r) => r.textContent);
    expect(rows[1]).toContain("Ready for review");
    expect(rows[1]).toContain("Not yet");
    expect(rows[1]).toContain("Its Pack will be deleted in 2 days unless you open it");
    expect(rows[2]).toContain("Greenhouse");
    expect(rows[2]).toContain("Submitted, no Pack");
    expect(rows[2]).toContain("No response");
    expect(rows[2]).toContain("$0.0061");

    fireEvent.click(opened);
    expect(onOpen).toHaveBeenCalledTimes(1);
    expect(onOpen).toHaveBeenCalledWith("b");
    // A click anywhere on the row opens its Pack too.
    fireEvent.click(screen.getByText("Greenhouse"));
    expect(onOpen).toHaveBeenCalledTimes(2);
    expect(onOpen).toHaveBeenLastCalledWith("b");
  });

  it("sums up the Applications: Submitted, Interviews, awaiting an Outcome, the average and total cost", async () => {
    const list = [
      { ...row, id: "a", title: "A", status: "ready", cost_usd: "0.0100" },
      { ...row, id: "b", title: "B", status: "submitted", submitted_at: "2026-11-04T10:00:00Z", outcome: "offer", cost_usd: "0.0300" },
      { ...row, id: "c", title: "C", status: "submitted", submitted_at: "2026-11-05T10:00:00Z", outcome: "interview", cost_usd: "0" },
      { ...row, id: "d", title: "D", status: "no_pack", submitted_at: "2026-11-06T10:00:00Z", own_resume: true, cost_usd: "0" },
    ];
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(list))));
    const onBrowse = vi.fn();
    render(<Applications onOpen={() => {}} onBrowse={onBrowse} />);

    const summary = await screen.findByRole("region", { name: "Summary" });
    const stat = (label: string) => within(summary).getByText(label).parentElement?.textContent;
    expect(stat("Submitted")).toContain("3");
    expect(stat("Interviews")).toContain("2");
    expect(stat("Awaiting an Outcome")).toContain("1");
    expect(stat("Avg Pack cost")).toContain("$0.0200");
    expect(stat("Avg Pack cost")).toContain("across 2 Packs");
    expect(screen.getByText("AI cost of these Applications").parentElement?.textContent).toContain("$0.0400");

    fireEvent.click(screen.getByRole("button", { name: "Browse Postings" }));
    expect(onBrowse).toHaveBeenCalled();
  });

  it("colours each status and Outcome by how it stands", async () => {
    const statuses = ["generating", "waiting", "ready", "reviewed", "submitted", "no_pack"];
    const outcomes = ["interview", "offer", "rejected", "no_response", null, null];
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        new Response(
          JSON.stringify(
            statuses.map((status, i) => ({ ...row, id: status, title: status, status, outcome: outcomes[i] })),
          ),
        ),
      ),
    );
    render(<Applications onOpen={() => {}} onBrowse={() => {}} />);

    await screen.findByText("Writing the Pack");
    const pill = (text: string) => screen.getByText(text, { selector: ".pill" }).className;
    expect(pill("Writing the Pack")).toBe("pill pill-cyan");
    expect(pill("Pack waiting")).toBe("pill pill-amber");
    expect(pill("Ready for review")).toBe("pill pill-cyan");
    expect(pill("Reviewed")).toBe("pill pill-green");
    expect(pill("Submitted")).toBe("pill pill-green");
    expect(pill("No Pack")).toBe("pill");
    expect(pill("Interview")).toBe("pill pill-green");
    expect(pill("Offer")).toBe("pill pill-green");
    expect(pill("Rejected")).toBe("pill pill-red");
    expect(pill("No response")).toBe("pill");
    expect(screen.getAllByText("None yet")[0].className).toBe("muted");
  });

  it("says when there are no Applications", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("[]")));

    render(<Applications onOpen={() => {}} onBrowse={() => {}} />);

    expect(await screen.findByText(/No Applications yet/)).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Summary" })).toBeNull();
    expect(screen.queryByText("AI cost of these Applications")).toBeNull();
  });
});

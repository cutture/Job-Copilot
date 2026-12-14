import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { CheckIns, Funnel } from "./Funnel";
import { fakeApi } from "./test/fakeApi";
import { watchScrolls } from "./test/scrolls";

const stages = { matches: 10, apply_clicks: 4, submitted: 3, reported: 2, waiting: 1, interviews: 1, offers: 0 };
const funnel = {
  sources: [{ source: "Greenhouse", ...stages }],
  total: stages,
  bands: [
    { band: "High", reported: 31, interviews: 4, waiting: 0, judged: true },
    { band: "Medium", reported: 2, interviews: 1, waiting: 1, judged: false },
    { band: "Low", reported: 0, interviews: 0, waiting: 0, judged: false },
  ],
};

describe("Funnel", () => {
  it("shows each stage and the rate between them, waiting Applications counted apart", async () => {
    fakeApi({ "GET /api/funnel": funnel });
    render(<Funnel />);

    const table = await screen.findByRole("table", { name: "Stages by Source" });
    const greenhouse = within(table).getByRole("row", { name: /^Greenhouse/ });
    expect(greenhouse.textContent).toBe("Greenhouse104 (40%)3 (75%)1 (50% of 2 reported)0 (0%)1");
    expect(screen.getByText("1 Submitted is still waiting for an Outcome.")).toBeTruthy();
  });

  it("sums up each stage from the All Sources row, with its rate and a bar as long as the rate", async () => {
    fakeApi({ "GET /api/funnel": { ...funnel, total: { ...stages, interviews: 0, reported: 0 } } });
    render(<Funnel />);

    const summary = await screen.findByRole("region", { name: "Summary" });
    const stat = (label: string) => within(summary).getByText(label).closest(".card")!;
    expect(stat("Matches").textContent).toContain("10");
    expect(stat("Apply clicks").textContent).toContain("40% of Matches");
    expect(stat("Submitted").textContent).toContain("75% of Apply clicks");
    expect(stat("Interviews").textContent).toContain("no rate yet · of 0 reported");
    expect(stat("Offers").textContent).toContain("no rate yet");
    expect((stat("Apply clicks").querySelector(".bar span") as HTMLElement).style.width).toBe("40%");
    expect((stat("Interviews").querySelector(".bar span") as HTMLElement).style.width).toBe("0%");
    expect((stat("Matches").querySelector(".bar span") as HTMLElement).style.width).toBe("100%");
  });

  it("leaves the Matches bar empty when there are no Matches", async () => {
    const none = { matches: 0, apply_clicks: 0, submitted: 0, reported: 0, waiting: 0, interviews: 0, offers: 0 };
    fakeApi({ "GET /api/funnel": { sources: [], total: none, bands: [] } });
    render(<Funnel />);

    const matches = within(await screen.findByRole("region", { name: "Summary" })).getByText("Matches").closest(".card")!;
    expect((matches.querySelector(".bar span") as HTMLElement).style.width).toBe("0%");
  });

  it("counts Interviews by Band, never as a percentage, until 30 Outcomes are reported", async () => {
    fakeApi({ "GET /api/funnel": funnel });
    render(<Funnel />);

    const table = await screen.findByRole("table", { name: "Interviews by Band" });
    expect(within(table).getByRole("row", { name: /^High/ }).textContent).toBe("High314 of 31 reported0");
    expect(within(table).getByRole("row", { name: /^Medium/ }).textContent).toBe(
      "Medium21 of 2 reported · too few to judge1",
    );
    expect(table.textContent).not.toContain("%");
  });
});

describe("CheckIns", () => {
  it("scrolls into view once there are Check-ins, when asked", async () => {
    const scrolled = watchScrolls();
    fakeApi({
      "GET /api/check-ins": [
        { application_id: "a", title: "Applied AI Engineer", employer: "Example Labs", submitted_at: "2026-11-01T10:00:00Z" },
      ],
    });
    render(<CheckIns scrollTo />);

    await vi.waitFor(() => expect(scrolled).toEqual(["check-in"]));
  });

  it("asks about an Application with no Outcome, and clears it once one is reported", async () => {
    const api = fakeApi({
      "GET /api/check-ins": () =>
        new Response(
          JSON.stringify([
            { application_id: "a", title: "Applied AI Engineer", employer: "Example Labs", submitted_at: "2026-11-01T10:00:00Z" },
          ]),
        ),
      "PUT /api/applications/a/outcome": () => new Response("{}"),
    });
    render(<CheckIns />);

    const check = await screen.findByRole("group", { name: "Applied AI Engineer at Example Labs" });
    expect(check.textContent).toContain("Applied AI Engineer at Example Labs");
    fireEvent.click(within(check).getByRole("button", { name: "No response" }));

    await vi.waitFor(() => expect(screen.queryByRole("region", { name: "Check-in" })).toBeNull());
    expect(api.calls).toContainEqual({ method: "PUT", url: "/api/applications/a/outcome", body: { outcome: "no_response" } });
  });

  it("shows the oldest in the pill with every Outcome, and the rest behind +N more", async () => {
    const waiting = (id: string, title: string, day: string) => ({
      application_id: id,
      title,
      employer: "Example Labs",
      submitted_at: `2026-11-${day}T10:00:00Z`,
    });
    const api = fakeApi({
      "GET /api/check-ins": () =>
        new Response(
          JSON.stringify([
            waiting("a", "Applied AI Engineer", "01"),
            waiting("b", "ML Engineer", "02"),
            waiting("c", "Data Engineer", "03"),
          ]),
        ),
      "PUT /api/applications/a/outcome": () => new Response("{}"),
      "PUT /api/applications/c/outcome": () => new Response("{}"),
    });
    render(<CheckIns />);

    const oldest = await screen.findByRole("group", { name: "Applied AI Engineer at Example Labs" });
    expect(within(oldest).getAllByRole("button").map((button) => button.textContent)).toEqual([
      "Interview",
      "Offer",
      "Rejected",
      "No response",
    ]);
    expect(screen.queryByRole("group", { name: "ML Engineer at Example Labs" })).toBeNull();

    const more = screen.getByRole("button", { name: "+2 more" });
    expect(more.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(more);
    expect(more.getAttribute("aria-expanded")).toBe("true");
    // Escape closes the rest and returns to the toggle; a click outside closes them too.
    fireEvent.keyDown(document, { key: "Escape" });
    expect(more.getAttribute("aria-expanded")).toBe("false");
    expect(document.activeElement).toBe(more);
    fireEvent.click(more);
    fireEvent.mouseDown(document.body);
    expect(screen.queryByRole("group", { name: "Data Engineer at Example Labs" })).toBeNull();
    fireEvent.click(more);
    fireEvent.click(within(screen.getByRole("group", { name: "Data Engineer at Example Labs" })).getByRole("button", { name: "Offer" }));
    await vi.waitFor(() => expect(screen.queryByRole("group", { name: "Data Engineer at Example Labs" })).toBeNull());

    // Reporting the oldest brings the next one into the pill; one left needs no "+N more".
    fireEvent.click(within(oldest).getByRole("button", { name: "Interview" }));
    expect(await screen.findByRole("group", { name: "ML Engineer at Example Labs" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /more$/ })).toBeNull();
    expect(api.calls).toContainEqual({ method: "PUT", url: "/api/applications/c/outcome", body: { outcome: "offer" } });
    expect(api.calls).toContainEqual({ method: "PUT", url: "/api/applications/a/outcome", body: { outcome: "interview" } });
  });

  it("says when the Check-in couldn't load, and retries", async () => {
    let fail = true;
    fakeApi({ "GET /api/check-ins": () => (fail ? new Response("{}", { status: 500 }) : new Response("[]")) });
    render(<CheckIns />);

    expect((await screen.findByRole("alert")).textContent).toContain("couldn't check");
    fail = false;
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await vi.waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
  });

  it("shows nothing when nothing is waiting", async () => {
    fakeApi({ "GET /api/check-ins": () => new Response("[]") });
    render(<CheckIns />);

    await vi.waitFor(() => expect(screen.queryByRole("region", { name: "Check-in" })).toBeNull());
  });
});

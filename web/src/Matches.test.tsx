import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { Matches, Origin } from "./Matches";
import type { RatedPosting } from "./Matches";
import { fakeApi } from "./test/fakeApi";

function rated(id: string, title: string, band: string, nice_met = 0): RatedPosting {
  return {
    id,
    title,
    source: "Manual Source",
    posting_type: "employment",
    created_at: new Date().toISOString(),
    match: {
      band,
      nice_met,
      reasons: [`Reason for ${title}`],
      gaps: ["Kubernetes: no Evidence found"],
      profile_prompts: ["Add your seniority to your Profile"],
      requirements: [
        { requirement: "Python", kind: "must_have", quote: "5+ years of Python", result: "met", evidence: ["Shipped Python services"], gap: null },
        { requirement: "Kubernetes", kind: "must_have", quote: "Kubernetes in production", result: "missing", evidence: [], gap: null },
        { requirement: "English", kind: "hard_blocker", quote: null, result: "met", evidence: ["Your Profile: English"], gap: null, profile_field: "languages" },
        { requirement: "Work in Canada", kind: "hard_blocker", quote: "authorised to work in Canada", result: "unknown", evidence: [], gap: null, profile_field: "work_authorization" },
      ],
    },
  } as RatedPosting;
}

// Nothing is selected until a Match is picked, as the person does by clicking its row.
const pick = (title: string) => fireEvent.click(screen.getByRole("button", { name: `View ${title}` }));

describe("Origin", () => {
  it("credits the Source with its own text and link", () => {
    render(
      <Origin
        posting={{
          source: "Greenhouse",
          employer: "Northwind Labs",
          created_at: new Date().toISOString(),
          credit_url: "https://job-boards.greenhouse.io/northwindlabs",
          credit_text: "on Greenhouse job board",
        }}
      />,
    );

    const link = screen.getByRole("link", { name: "Northwind Labs on Greenhouse job board" });
    expect(link.getAttribute("href")).toBe("https://job-boards.greenhouse.io/northwindlabs");
  });

  it("credits a job feed as via the feed", () => {
    render(
      <Origin
        posting={{
          source: "Jobicy",
          employer: "Northwind Labs",
          created_at: new Date().toISOString(),
          credit_url: "https://jobicy.com/jobs/9001-invented-role",
          credit_text: "via Jobicy",
        }}
      />,
    );

    expect(screen.getByRole("link", { name: "Northwind Labs via Jobicy" })).toBeTruthy();
  });
});

describe("Matches", () => {
  const all = [
    rated("a", "Plain High", "High", 0),
    rated("b", "Best High", "High", 2),
    rated("c", "Some Medium", "Medium"),
    rated("d", "Hidden Low", "Low"),
  ];

  it("applies to the selected Match, or opens its Application once started", () => {
    const onApply = vi.fn();
    const started = { ...rated("e", "Started High", "High", 3), application_id: "app-1" };
    render(<Matches postings={[...all, started]} onAddToProfile={() => {}} onApply={onApply} onDelete={() => {}} />);
    pick("Started High");

    fireEvent.click(screen.getByRole("button", { name: "Open Application Pack" }));
    fireEvent.click(screen.getByRole("button", { name: "View Plain High" }));
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));

    expect(onApply.mock.calls.map(([posting]) => posting.id)).toEqual(["e", "a"]);
  });

  it("deletes a Match's Job Posting after one confirmation that names its Application", () => {
    const onDelete = vi.fn();
    const started = { ...rated("e", "Started High", "High", 3), application_id: "app-1" };
    render(<Matches postings={[...all, started]} onAddToProfile={() => {}} onApply={() => {}} onDelete={onDelete} />);
    pick("Started High");

    fireEvent.click(screen.getByRole("button", { name: "Delete Posting" }));
    expect(screen.getByText(/Its Application and Application Pack go too/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Yes, delete" }));

    expect(onDelete.mock.calls.map(([posting]) => posting.id)).toEqual(["e"]);
  });

  it.each([
    ["added", "Profile changed: Evidence you added may cover a Requirement this rating found missing."],
    ["deleted", "Profile changed: Evidence this rating relied on was deleted."],
    [
      "both",
      "Profile changed: you added Evidence that may cover a missing Requirement, and deleted Evidence this rating relied on.",
    ],
    [null, "Profile changed: your Evidence changed since this rating."],
  ] as const)("says what changed on the Profile: %s", (change, note) => {
    const changed = rated("a", "Changed High", "High", 9);
    changed.match.profile_changed = true;
    changed.match.profile_change = change;
    render(<Matches postings={[changed]} onAddToProfile={() => {}} onApply={() => {}} onDelete={() => {}} />);
    pick("Changed High");

    // The row and Fit card also tag it "Profile changed"; the note says how.
    expect(screen.getAllByText("Profile changed")).toHaveLength(2);
    const shown = screen.getByText(/^Profile changed:/).textContent;
    expect(shown).toBe(`${note} A Rescore judges it against your Profile now.`);
  });

  it("groups by Band, sorts by nice-to-haves met and collapses Low but counts it", () => {
    render(<Matches postings={all} onAddToProfile={() => {}} onApply={() => {}} onDelete={() => {}} />);

    expect(screen.getByRole("region", { name: "Matches" }).textContent).toContain("2 High · 1 Medium");
    expect(screen.getByRole("heading", { name: "High (2)" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Medium (1)" })).toBeTruthy();
    const titles = screen.getAllByRole("button", { name: /^View / }).map((b) => b.getAttribute("aria-label"));
    expect(titles).toEqual(["View Best High", "View Plain High", "View Some Medium"]);
    expect(screen.queryByRole("button", { name: "View Hidden Low" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Show Low (1)" }));

    expect(screen.getByRole("button", { name: "View Hidden Low" })).toBeTruthy();
  });

  it("shows every Requirement with its quote and Evidence, and labels the rating an estimate", () => {
    render(<Matches postings={all} onAddToProfile={() => {}} onApply={() => {}} onDelete={() => {}} />);
    pick("Best High");

    expect(screen.getByRole("heading", { name: "Best High" })).toBeTruthy();
    expect(screen.getByText("Reason for Best High")).toBeTruthy();
    expect(screen.getByText("“5+ years of Python”")).toBeTruthy();
    expect(screen.getByText("Shipped Python services")).toBeTruthy();
    expect(screen.getByText("Add your seniority to your Profile")).toBeTruthy();
    expect(screen.getByText(/doesn't predict the employer's decision/)).toBeTruthy();
  });

  it("offers one-click Add to Profile on a gap", () => {
    const add = vi.fn();
    render(<Matches postings={all} onAddToProfile={add} onApply={() => {}} onDelete={() => {}} />);
    pick("Best High");

    expect(screen.getByText("No Evidence found")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Add to Profile" }));

    expect(add).toHaveBeenCalledWith("Kubernetes");
  });

  it("sends an empty Profile field to the Profile rather than asking for Evidence", () => {
    const add = vi.fn();
    render(<Matches postings={all} onAddToProfile={add} onApply={() => {}} onDelete={() => {}} />);
    pick("Best High");

    expect(screen.getByText("Your Profile: English")).toBeTruthy();
    expect(screen.getAllByText("No Evidence found")).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "Update your Profile" }));

    expect(add).toHaveBeenCalledWith("");
  });

  it("selects nothing until a Match is picked, and keeps the pick while the list reloads", () => {
    const noop = () => {};
    const { rerender } = render(<Matches postings={all} onAddToProfile={noop} onApply={noop} onDelete={noop} />);

    // Opening Job Postings leaves the focus where it was.
    expect(document.activeElement).not.toBe(screen.getByText("Pick a Match to see why it fits."));
    for (const row of screen.getAllByRole("button", { name: /^View / })) {
      expect(row.getAttribute("aria-current")).toBeNull();
    }
    expect(screen.queryByRole("region", { name: "Requirement Results" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "View Some Medium" }));

    expect(screen.getByRole("heading", { name: "Some Medium" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "View Some Medium" }).getAttribute("aria-current")).toBe("true");
    expect(screen.queryByText("Pick a Match to see why it fits.")).toBeNull();
    expect(screen.getByRole("region", { name: "Requirement Results" })).toBeTruthy();

    // The list reloads with new data: the pick stays.
    rerender(
      <Matches postings={[...all, rated("e", "New High", "High", 5)]} onAddToProfile={noop} onApply={noop} onDelete={noop} />,
    );
    expect(screen.getByRole("button", { name: "View Some Medium" }).getAttribute("aria-current")).toBe("true");

    // The picked Match is gone, deleted from its own detail: the prompt comes back rather than
    // another Match, and takes the focus its Delete button had.
    screen.getByRole("button", { name: "Delete Posting" }).focus();
    rerender(<Matches postings={all.filter((p) => p.id !== "c")} onAddToProfile={noop} onApply={noop} onDelete={noop} />);
    expect(document.activeElement).toBe(screen.getByText("Pick a Match to see why it fits."));
    expect(screen.queryByRole("heading", { name: "Best High" })).toBeNull();
  });

  it("says there are no Matches unless a card above explains it, and keeps the slots it's given", () => {
    const { rerender } = render(
      <Matches
        postings={[]}
        watchlist={<p>The Watchlist card</p>}
        pending={<p>Postings not rated yet</p>}
        onAddToProfile={() => {}}
        onApply={() => {}}
        onDelete={() => {}}
      />,
    );

    expect(screen.getByText("No Matches yet.")).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Requirement Results" })).toBeNull();
    expect(screen.getByText("The Watchlist card")).toBeTruthy();
    expect(within(screen.getByRole("region", { name: "Matches" })).getByText("Postings not rated yet")).toBeTruthy();

    rerender(<Matches postings={[]} explained onAddToProfile={() => {}} onApply={() => {}} onDelete={() => {}} />);
    expect(screen.queryByText("No Matches yet.")).toBeNull();
  });
});

describe("Fit", () => {
  // The Fit card is named by its posting's title.
  const fit = () => screen.getByRole("region", { name: "Applied AI Engineer" });
  const show = (posting: RatedPosting) => {
    render(<Matches postings={[posting]} onAddToProfile={() => {}} onApply={() => {}} onDelete={() => {}} />);
    pick(posting.title);
  };

  it("counts Requirements met of all, never as a percentage, and names a Hard Blocker not met", () => {
    const posting = { ...rated("a", "Applied AI Engineer", "Medium"), salary_note: "Slightly below your minimum" };
    show(posting);

    // Python and English are Met; Kubernetes is Missing and Work in Canada Unknown.
    expect(within(fit()).getByRole("img", { name: "Requirements met: 2 of 4" })).toBeTruthy();
    expect(within(fit()).getByText("2 of 4")).toBeTruthy();
    expect(within(fit()).getByText("Hard Blocker not met: Work in Canada (Unknown)")).toBeTruthy();
    expect(within(fit()).getByText("Slightly below your minimum")).toBeTruthy();
    expect(fit().textContent).not.toMatch(/%/);
    expect(screen.getByRole("heading", { name: "Why it fits" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Held back by" })).toBeTruthy();
  });

  it("counts a Partial as not met, and says when every Hard Blocker is met or there are none", () => {
    const posting = rated("a", "Applied AI Engineer", "High");
    posting.match.requirements = [
      { requirement: "Python", kind: "must_have", quote: "Python", result: "partial", evidence: ["Some Python"], gap: null },
      { requirement: "English", kind: "hard_blocker", quote: null, result: "met", evidence: ["Your Profile: English"], gap: null },
    ];
    show(posting);
    expect(within(fit()).getByRole("img", { name: "Requirements met: 1 of 2" })).toBeTruthy();
    expect(within(fit()).getByText("Hard Blockers met")).toBeTruthy();

    cleanup();
    posting.match.requirements = posting.match.requirements.slice(0, 1);
    show(posting);
    expect(within(fit()).getByRole("img", { name: "Requirements met: 0 of 1" })).toBeTruthy();
    expect(within(fit()).getByText("No Hard Blockers")).toBeTruthy();
  });
});

describe("Rescore", () => {
  const routes = (estimate: object) => ({
    "POST /api/rescore/estimate": estimate,
    "POST /api/rescore": new Response(null, { status: 202 }),
  });
  const noop = () => {};

  it("shows the estimate first, and Rescores one Match only once it's confirmed", async () => {
    const api = fakeApi(routes({ ids: ["1"], count: 1, full_ratings: 0, cost_usd: "0.0012", model: "Claude Haiku 5.5", free: false }));
    const rescored = vi.fn();
    render(
      <Matches
        postings={[rated("1", "Applied AI Engineer", "High")]}
        onAddToProfile={noop}
        onApply={noop}
        onDelete={noop}
        onRescored={rescored}
      />,
    );
    pick("Applied AI Engineer");

    fireEvent.click(screen.getByRole("button", { name: "Rescore" }));
    expect(await screen.findByText(/Rescore 1 Match for about \$0\.0012 with Claude Haiku 5\.5\?/)).toBeTruthy();
    // It opens in the Fit card, by the button, and takes focus.
    const question = within(screen.getByRole("region", { name: "Applied AI Engineer" })).getByRole("alertdialog");
    expect(document.activeElement).toBe(question);
    expect(api.calls).toEqual([{ method: "POST", url: "/api/rescore/estimate", body: { job_posting_ids: ["1"] } }]);
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("alertdialog")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Rescore" }));
    await screen.findByText(/Rescore 1 Match for about/);
    fireEvent.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Rescore" }));

    await vi.waitFor(() => expect(rescored).toHaveBeenCalled());
    expect(api.calls.at(-1)).toEqual({ method: "POST", url: "/api/rescore", body: { job_posting_ids: ["1"] } });
  });

  it("selects every Match not applied to, and says what a free or full Rescore means", async () => {
    const api = fakeApi(routes({ ids: ["1", "2"], count: 2, full_ratings: 1, cost_usd: "0", model: "Groq GPT-OSS 120B", free: true }));
    const applied = { ...rated("3", "Data Engineer", "Medium"), application_id: "a" };
    render(
      <Matches
        postings={[rated("1", "Applied AI Engineer", "High"), rated("2", "ML Engineer", "High"), applied]}
        onAddToProfile={noop}
        onApply={noop}
        onDelete={noop}
      />,
    );

    // An applied Match keeps its rating, so it can't be ticked; Rescore selected waits for a tick.
    expect(screen.queryByLabelText("Select Data Engineer")).toBeNull();
    expect(screen.queryByRole("button", { name: /^Rescore selected/ })).toBeNull();
    fireEvent.click(screen.getByLabelText("Select all you haven't applied to"));
    fireEvent.click(screen.getByRole("button", { name: "Rescore selected (2)" }));

    expect(await screen.findByText(/Rescore 2 Matches free with Groq GPT-OSS 120B\?/)).toBeTruthy();
    expect(screen.getByText(/rated in full this once/)).toBeTruthy();
    expect(api.calls[0]).toEqual({ method: "POST", url: "/api/rescore/estimate", body: { job_posting_ids: ["1", "2"] } });
  });

  it("forgets a tick on a Match that's since been applied to", () => {
    fakeApi(routes({}));
    const first = rated("1", "Applied AI Engineer", "High");
    const { rerender } = render(
      <Matches postings={[first, rated("2", "ML Engineer", "High")]} onAddToProfile={noop} onApply={noop} onDelete={noop} />,
    );
    fireEvent.click(screen.getByLabelText("Select Applied AI Engineer"));
    expect(screen.getByRole("button", { name: "Rescore selected (1)" })).toBeTruthy();

    rerender(
      <Matches
        postings={[{ ...first, application_id: "a" }, rated("2", "ML Engineer", "High")]}
        onAddToProfile={noop}
        onApply={noop}
        onDelete={noop}
      />,
    );
    expect(screen.queryByRole("button", { name: /^Rescore selected/ })).toBeNull();
    expect(screen.getByText("Nothing rescores automatically.")).toBeTruthy();
  });

  it("Rescores from a Match's own row, sending only the Matches that can be Rescored", async () => {
    // One of the two ticked was applied to meanwhile, so the estimate leaves it out.
    const api = fakeApi(routes({ ids: ["2"], count: 1, full_ratings: 0, cost_usd: "0.0004", model: "Claude Haiku 5.5", free: false }));
    render(
      <Matches
        postings={[rated("1", "Applied AI Engineer", "High"), rated("2", "ML Engineer", "High")]}
        onAddToProfile={noop}
        onApply={noop}
        onDelete={noop}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "Rescore ML Engineer" }));
    expect(await screen.findByText(/If that model fails, the next one on your Fallback List takes over/)).toBeTruthy();
    fireEvent.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Rescore" }));

    await vi.waitFor(() => expect(api.calls.at(-1)).toEqual({ method: "POST", url: "/api/rescore", body: { job_posting_ids: ["2"] } }));
  });

  it("shows a Rescore under way and what a Rescore changed", () => {
    const changed = rated("1", "Applied AI Engineer", "High");
    changed.match.previous_band = "Medium";
    const running = { ...rated("2", "ML Engineer", "High"), rescoring: true };
    const applied = { ...rated("3", "Data Engineer", "High"), application_id: "a" };
    render(<Matches postings={[changed, running, applied]} onAddToProfile={noop} onApply={noop} onDelete={noop} />);
    pick("Applied AI Engineer");

    expect(screen.getByText("Rescored: was Medium.")).toBeTruthy();
    expect(screen.getByText(/Rescoring…/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "View Data Engineer" }));
    expect(screen.queryByRole("button", { name: "Rescore" })).toBeNull();
  });
});

describe("Nearby", () => {
  it("labels a Match in the same state or region as a chosen place", () => {
    const nearby = { ...rated("1", "Applied AI Engineer", "High"), nearby: true };
    render(<Matches postings={[nearby, rated("2", "ML Engineer", "High")]} onAddToProfile={() => {}} onApply={() => {}} onDelete={() => {}} />);
    pick("Applied AI Engineer");

    // Once on its row and once in its detail once picked; the other Match has none.
    expect(screen.getAllByText("Nearby")).toHaveLength(2);
  });
});

import { describe, expect, it } from "vitest";
import { partitionPostings } from "./JobPostings";
import type { JobPosting } from "./JobPostings";
import type { Match } from "./Matches";

// An invented posting, not yet rated; each test changes only what it's about.
function posting(id: string, changes: Partial<JobPosting> = {}): JobPosting {
  return {
    id,
    title: `Posting ${id}`,
    status: "processed",
    posting_type: null,
    filter_reason: null,
    salary_note: null,
    source: "Pasted",
    created_at: "2026-11-08T06:00:00Z",
    ...changes,
  };
}
const match: Match = { band: "High", nice_met: 0, reasons: [], gaps: [], profile_prompts: [], requirements: [], profile_changed: false };

describe("partitionPostings", () => {
  it("puts postings with a Match among the rated", () => {
    const groups = partitionPostings([posting("a", { match }), posting("b")]);
    expect(groups.rated.map((p) => p.id)).toEqual(["a"]);
  });

  it("lists postings not yet rated, but not those waiting or filtered", () => {
    const groups = partitionPostings([
      posting("a"),
      posting("b", { rating_state: "waiting" }),
      posting("c", { status: "filtered" }),
      posting("d", { match }),
    ]);
    expect(groups.notRated.map((p) => p.id)).toEqual(["a"]);
  });

  it("counts postings waiting to be rated", () => {
    const groups = partitionPostings([posting("a", { rating_state: "waiting" }), posting("b", { rating_state: "waiting" })]);
    expect(groups.waiting).toBe(2);
  });

  it("sets Filtered Postings apart", () => {
    const groups = partitionPostings([posting("a", { status: "filtered" }), posting("b")]);
    expect(groups.filtered.map((p) => p.id)).toEqual(["a"]);
  });

  it("is processing while a title, a rating or a Rescore is under way", () => {
    expect(partitionPostings([posting("a")]).processing).toBe(false);
    expect(partitionPostings([posting("a", { status: "queued" })]).processing).toBe(true);
    expect(partitionPostings([posting("a", { rating_state: "rating" })]).processing).toBe(true);
    expect(partitionPostings([posting("a", { match, rescoring: true })]).processing).toBe(true);
  });

  it("finds no Matches this time only when the Filter set every posting aside", () => {
    expect(partitionPostings([posting("a", { status: "filtered" })]).noMatchesThisTime).toBe(true);
    expect(partitionPostings([posting("a", { status: "filtered" }), posting("b")]).noMatchesThisTime).toBe(false);
    expect(partitionPostings([posting("a", { status: "filtered" }), posting("b", { match })]).noMatchesThisTime).toBe(false);
    expect(
      partitionPostings([posting("a", { status: "filtered" }), posting("b", { rating_state: "waiting" })]).noMatchesThisTime,
    ).toBe(false);
    expect(partitionPostings([]).noMatchesThisTime).toBe(false);
  });

  it("counts open Matches whose Profile changed, not those already applied to", () => {
    const changed = { ...match, profile_changed: true };
    const groups = partitionPostings([
      posting("a", { match: changed }),
      posting("b", { match: changed, application_id: "app-1" }),
      posting("c", { match }),
    ]);
    expect(groups.profileChanged).toBe(1);
  });

  it("has nothing in any group before the list loads", () => {
    expect(partitionPostings(null)).toEqual({
      rated: [],
      notRated: [],
      waiting: 0,
      filtered: [],
      processing: false,
      noMatchesThisTime: false,
      profileChanged: 0,
    });
  });
});

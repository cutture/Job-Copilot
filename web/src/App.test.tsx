import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { POLL_MS } from "./usePolling";

const posting = {
  id: "1",
  title: "Senior GenAI Engineer",
  source: "Manual Source",
  status: "queued",
  posting_type: null,
  filter_reason: null,
  salary_note: null,
  created_at: "2026-11-02T00:00:00Z",
};

let paused: unknown[] = [];
let searching = false;
let profileName: string | null = null;
const profile = {
  resume_filename: null, resume_text: null, extraction_status: null, work_authorization: null, lives_in: null, education: null, search_window_days: 15,
  languages: ["English"], seniority: null, roles: [], work_type: "employment", min_pay: [],
  location_arrangements: ["remote"], location_places: [], custom_sections: [], show_photo: false, has_photo: false, photo_from_resume: false, evidence: [],
};

function respondWith(listed: unknown[][]) {
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (url === "/api/search") return new Response(JSON.stringify({ runs_left: 5, daily_limit: 5, searching }));
    if (url === "/api/watchlist") return new Response("[]");
    if (url === "/api/evals/status") return new Response(JSON.stringify({ failing: false, failing_since: null }));
    if (url === "/api/spending") return new Response(JSON.stringify({ level: "ok", warning: null }));
    if (url === "/api/paused-steps") return new Response(JSON.stringify(paused));
    if (url === "/api/check-ins") return new Response("[]");
    if (url === "/api/profile") return new Response(JSON.stringify({ ...profile, name: profileName }));
    if (url.startsWith("/api/job-postings/from/")) return new Response(JSON.stringify({ copies: 0 }));
    return init?.method === "POST"
      ? new Response("{}", { status: 201 })
      : new Response(JSON.stringify(listed.shift() ?? []));
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
  searching = false;
  profileName = null;
});

describe("pasting a Job Posting", () => {
  it("shows the required notice directly above the field", async () => {
    respondWith([[]]);
    render(<App />);
    const paste = await screen.findByRole("button", { name: "Paste a Job Posting" });
    expect(paste.getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByText(/own career page/)).toBeNull();
    fireEvent.click(paste);
    expect(paste.getAttribute("aria-expanded")).toBe("true");
    const notice = screen.getByText(/own career page/);
    const field = screen.getByLabelText("Paste a Job Posting");

    expect(notice.textContent).toBe(
      "Paste only from an employer's own career page, not sites like LinkedIn, Indeed or Upwork. The text goes to an LLM provider.",
    );
    expect(notice.compareDocumentPosition(field)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect(notice.nextElementSibling).toBe(field);
    await screen.findByText("No Job Postings yet");
  });

  it("sends the text and lists the new posting with its Source", async () => {
    const fetchMock = respondWith([[], [posting]]);
    render(<App />);
    await screen.findByText("No Job Postings yet");
    fireEvent.click(screen.getByRole("button", { name: "Paste a Job Posting" }));

    fireEvent.change(screen.getByLabelText("Paste a Job Posting"), {
      target: { value: "Senior GenAI Engineer" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Add posting" }));

    expect(await screen.findByText("Senior GenAI Engineer")).toBeTruthy();
    expect(screen.getByText("Manual Source")).toBeTruthy();
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/job-postings",
      expect.objectContaining({ body: JSON.stringify({ text: "Senior GenAI Engineer" }) }),
    );
  });

  it("updates the title by itself once the worker has processed the posting", async () => {
    const processed = { ...posting, title: "GenAI Developer at Northwind Labs", status: "received" };
    const fetchMock = respondWith([[], [posting], [processed]]);
    render(<App />);
    await screen.findByText("No Job Postings yet");
    fireEvent.click(screen.getByRole("button", { name: "Paste a Job Posting" }));

    fireEvent.change(screen.getByLabelText("Paste a Job Posting"), {
      target: { value: "Senior GenAI Engineer" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Add posting" }));

    expect(await screen.findByText("Working on the title…")).toBeTruthy();
    expect(
      await screen.findByText("GenAI Developer at Northwind Labs", {}, { timeout: 4000 }),
    ).toBeTruthy();
    expect(screen.queryByText("Working on the title…")).toBeNull();

    // Polling for the title stops; other panels' one-off loads may still land on a slow machine.
    const polls = () => fetchMock.mock.calls.filter(([url, init]) => url === "/api/job-postings" && !init).length;
    const pollsWhenDone = polls();
    await new Promise((resolve) => setTimeout(resolve, 2500));
    expect(polls()).toBe(pollsWhenDone);
  }, 10000);

  // Fetches of the list, which is what the server sees; posts and deletes don't count.
  const listFetches = (fetchMock: ReturnType<typeof respondWith>) =>
    fetchMock.mock.calls.filter(([url, init]) => url === "/api/job-postings" && !init).length;

  it("fetches the list once a tick while a search runs and postings are processed", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    searching = true;
    const fetchMock = respondWith(Array.from({ length: 20 }, () => [posting]));
    render(<App />);
    await screen.findByText("Working on the title…");
    const before = listFetches(fetchMock);

    // Both the search and the queued posting want the list refreshed; one fetch serves both.
    await vi.advanceTimersByTimeAsync(2 * POLL_MS);
    expect(listFetches(fetchMock) - before).toBe(2);
  });

  it("polls the list while a search runs, reads it once more as it ends, then stops", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    searching = true;
    const rated = { ...posting, status: "received", rating_state: "waiting" };
    const fetchMock = respondWith(Array.from({ length: 20 }, () => [rated]));
    render(<App />);
    await screen.findByText(/Searching your Watchlist/);
    // The dashboard starts polling once Search reports the search, a moment later.
    await vi.advanceTimersByTimeAsync(POLL_MS);
    const before = listFetches(fetchMock);

    // Each Source's postings are saved as the search goes, so they show while it runs.
    await vi.advanceTimersByTimeAsync(POLL_MS);
    // A tick's read lands a moment after the tick.
    await waitFor(() => expect(listFetches(fetchMock) - before).toBe(1));

    searching = false;
    await vi.advanceTimersByTimeAsync(POLL_MS);
    await waitFor(() => expect(screen.queryByText(/Searching your Watchlist/)).toBeNull());
    // The read as it ends follows the notice going, a render later.
    await waitFor(() => expect(listFetches(fetchMock) - before).toBe(3));
    const ended = listFetches(fetchMock);
    await vi.advanceTimersByTimeAsync(2 * POLL_MS);
    expect(listFetches(fetchMock)).toBe(ended);
  });

  it("clears the text and doesn't invite a retry when only the refresh fails", async () => {
    let lists = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init?: RequestInit) => {
        if (init?.method === "POST") return new Response("{}", { status: 201 });
        if (url !== "/api/job-postings") return new Response(url === "/api/watchlist" ? "[]" : "{}");
        lists += 1;
        return lists === 1 ? new Response("[]") : new Response("{}", { status: 500 });
      }),
    );
    render(<App />);
    await screen.findByText("No Job Postings yet");
    fireEvent.click(screen.getByRole("button", { name: "Paste a Job Posting" }));
    const field = screen.getByLabelText<HTMLTextAreaElement>("Paste a Job Posting");

    fireEvent.change(field, { target: { value: "Saved once" } });
    fireEvent.click(screen.getByRole("button", { name: "Add posting" }));

    expect((await screen.findByRole("alert")).textContent).toContain("was saved");
    expect(field.value).toBe("");
  });

  it("says when a step is paused and when it tries again", async () => {
    paused = [{ label: "Rating Matches", until: "2026-11-16T14:30:00Z", can_retry: true }];
    respondWith([[]]);
    render(<App />);

    expect(await screen.findByText(/Rating Matches is paused because its models kept failing/)).toBeTruthy();
    expect(screen.getByText(/or use Retry to try now/)).toBeTruthy();
    paused = [];
  });

  it("welcomes a first run with no postings at all", async () => {
    respondWith([[]]);
    render(<App />);

    expect(await screen.findByText("No Job Postings yet")).toBeTruthy();
    expect(screen.getByText(/Add employers you like, then search/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Add a job source" }));
    expect(await screen.findByLabelText("Add employer by careers page URL")).toBeTruthy();
  });

  it("says when every posting was filtered out", async () => {
    const filteredOut = { ...posting, id: "5", title: "Entwickler", status: "filtered", filter_reason: "Not written in English" };
    respondWith([[filteredOut, { ...filteredOut, id: "6" }]]);
    render(<App />);

    expect(await screen.findByText("No Matches this time")).toBeTruthy();
    expect(screen.getByText(/2 postings were filtered out/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "View filtered postings" }));
    expect(await screen.findAllByText("Entwickler")).toHaveLength(2);
  });

  it("says how many open Matches show Profile changed", async () => {
    const stale = {
      ...posting,
      id: "7",
      status: "received",
      rating_state: "rated",
      match: { band: "High", nice_met: 0, reasons: [], gaps: [], profile_prompts: [], requirements: [], rubric_version: 2, profile_changed: true },
    };
    respondWith([[stale]]);
    render(<App />);

    expect(
      await screen.findByText(/1 open Match shows Profile changed\. Nothing rescores automatically: tick the ones/),
    ).toBeTruthy();
  });

  it("retries rating a posting that couldn't be rated", async () => {
    const notRated = { ...posting, id: "4", title: "Platform Engineer", status: "not_rated" };
    const fetchMock = respondWith([[notRated], [{ ...notRated, status: "received" }]]);
    render(<App />);

    fireEvent.click(await screen.findByRole("button", { name: "Retry" }));

    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith("/api/job-postings/4/retry-rating", { method: "POST" }),
    );
  });

  it("collapses Filtered Postings but shows each one's reason", async () => {
    const passed = { ...posting, id: "2", title: "GenAI Engineer", status: "received", posting_type: "freelance", salary_note: "Slightly below your minimum" };
    const inThreeDays = new Date(Date.now() + 3 * 86_400_000).toISOString().slice(0, 10);
    const filtered = { ...posting, id: "3", title: "Entwickler", status: "filtered", filter_reason: "Not written in English", deletes_on: inThreeDays };
    respondWith([[passed, filtered]]);
    render(<App />);

    expect(await screen.findByText("GenAI Engineer")).toBeTruthy();
    expect(screen.getByText("Freelance")).toBeTruthy();
    expect(screen.getByText("Slightly below your minimum")).toBeTruthy();
    expect(screen.queryByText("Entwickler")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Show 1 Filtered Posting" }));

    expect(screen.getByText("Entwickler")).toBeTruthy();
    expect(screen.getByText("Not written in English")).toBeTruthy();
    expect(screen.getByText(/This posting will be deleted in 3 days\. Filtered Postings are kept 30 days/)).toBeTruthy();
  });

  it("counts postings waiting to be rated and shows postings being rated", async () => {
    const waiting = { ...posting, status: "received", rating_state: "waiting" };
    respondWith([[{ ...waiting, id: "8" }, { ...waiting, id: "9" }, { ...posting, id: "7", status: "received", rating_state: "rating" }]]);
    render(<App />);

    expect(await screen.findByText("2 postings waiting to be rated")).toBeTruthy();
    expect(screen.getByText("Rating…")).toBeTruthy();
  });

  it("says a posting no model could read is tried again on the next search", async () => {
    respondWith([[{ ...posting, status: "model_unavailable" }]]);
    render(<App />);

    expect(await screen.findByText(/We'll try again on your next search\./)).toBeTruthy();
  });

  it("opens the Profile with the item started when a gap is added", async () => {
    const match = {
      band: "Medium", nice_met: 0, reasons: [], gaps: [], profile_prompts: [],
      requirements: [{ requirement: "Kubernetes", kind: "must_have", quote: "Kubernetes", result: "missing", evidence: [], gap: null }],
    };
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) =>
        new Response(JSON.stringify(url === "/api/profile" ? profile : [{ ...posting, status: "received", rating_state: "rated", match }])),
      ),
    );
    render(<App />);

    fireEvent.click(await screen.findByRole("button", { name: "Add to Profile" }));

    expect(((await screen.findByLabelText("Add something your resume misses")) as HTMLInputElement).value).toBe("Kubernetes");
  });

  it("shows an error and keeps the text when saving fails", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (_url: string, init?: RequestInit) =>
        init?.method === "POST"
          ? new Response("{}", { status: 500 })
          : new Response("[]"),
      ),
    );
    render(<App />);
    await screen.findByText("No Job Postings yet");
    fireEvent.click(screen.getByRole("button", { name: "Paste a Job Posting" }));
    const field = screen.getByLabelText<HTMLTextAreaElement>("Paste a Job Posting");

    fireEvent.change(field, { target: { value: "Keep me" } });
    fireEvent.click(screen.getByRole("button", { name: "Add posting" }));

    expect((await screen.findByRole("alert")).textContent).toContain("couldn't save");
    expect(field.value).toBe("Keep me");
  });
});

describe("the icon bar", () => {
  const pages = ["Job Postings", "Applications", "Funnel", "Profile", "Eval Runs", "Settings"];

  it("names every page and marks the one that's open", async () => {
    respondWith([[]]);
    render(<App />);
    await screen.findByText("No Job Postings yet");
    const bar = screen.getByRole("navigation", { name: "Pages" });

    for (const page of pages) expect(within(bar).getByRole("button", { name: page })).toBeTruthy();
    expect(within(bar).getByRole("button", { name: "Job Postings" }).getAttribute("aria-pressed")).toBe("true");

    fireEvent.click(within(bar).getByRole("button", { name: "Funnel" }));

    expect(within(bar).getByRole("button", { name: "Funnel" }).getAttribute("aria-pressed")).toBe("true");
    expect(within(bar).getByRole("button", { name: "Job Postings" }).getAttribute("aria-pressed")).toBe("false");
    expect(screen.getByRole("heading", { level: 1, name: "Funnel" })).toBeTruthy();
  });

  it("shows the Profile name's initials, which open the Profile", async () => {
    profileName = "Alex van Example";
    respondWith([[]]);
    render(<App />);

    const avatar = await screen.findByRole("button", { name: "Your Profile" });
    await waitFor(() => expect(avatar.textContent).toBe("AE"));

    fireEvent.click(avatar);

    expect(screen.getByRole("button", { name: "Profile" }).getAttribute("aria-pressed")).toBe("true");
  });

  it("shows a person icon when the Profile has no name", async () => {
    respondWith([[]]);
    render(<App />);
    await screen.findByText("No Job Postings yet");

    const avatar = screen.getByRole("button", { name: "Your Profile" });
    expect(avatar.textContent).toBe("");
    expect(avatar.querySelector("svg")).toBeTruthy();
  });

  it("reads the name again when the page changes, so a saved name shows", async () => {
    respondWith([[]]);
    render(<App />);
    await screen.findByText("No Job Postings yet");

    profileName = "Sam Sample";
    fireEvent.click(screen.getByRole("button", { name: "Applications" }));

    await waitFor(() => expect(screen.getByRole("button", { name: "Your Profile" }).textContent).toBe("SS"));
  });
});

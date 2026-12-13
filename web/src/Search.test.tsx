import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { SearchNotices, SearchNow, Watchlist, useSearch } from "./Search";
import { POLL_MS } from "./usePolling";

type Call = { url: string; method: string; body: string };

function serve(routes: Record<string, () => Response>) {
  const calls: Call[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      const method = init?.method ?? "GET";
      calls.push({ url, method, body: String(init?.body ?? "") });
      return routes[`${method} ${url}`]?.() ?? new Response("{}", { status: 404 });
    }),
  );
  return calls;
}

// The header's Search now and the Watchlist card, sharing one search, as the Job Postings screen has them.
function Search({ onProgress, onSearching }: { onProgress: () => void; onSearching: (searching: boolean) => void }) {
  const search = useSearch(onProgress, onSearching);
  return (
    <>
      <SearchNow search={search} />
      <SearchNotices search={search} />
      <Watchlist search={search} />
    </>
  );
}

// A Job feed's description, shown while it isn't on the Watchlist.
const about = (feed: string) => screen.queryByText(new RegExp(`^${feed}: `))?.textContent ?? null;

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const status = (runs_left: number, searching = false) => json({ runs_left, daily_limit: 5, searching });

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("Search", () => {
  it("shows runs left and each failing Source", async () => {
    serve({
      "GET /api/search": () => status(3),
      "GET /api/watchlist": () =>
        json([
          { id: "a", name: "Northwind Labs", source: "Greenhouse", failure: "We couldn't reach Northwind Labs on Greenhouse." },
          { id: "b", name: "Contoso", source: "Greenhouse", failure: null },
        ]),
    });

    render(<Search onProgress={() => {}} onSearching={() => {}} />);

    expect(await screen.findByText("3 of 5 runs left today")).toBeTruthy();
    // The header button keeps its name and is described by the runs left.
    const button = screen.getByRole("button", { name: "Search now" });
    expect(button.textContent).toBe("Search now · 3/5");
    expect(document.getElementById(button.getAttribute("aria-describedby")!)!.textContent).toBe("3 of 5 runs left today");
    expect(screen.queryByText("Searching…")).toBeNull();
    expect(screen.getByText("We couldn't reach Northwind Labs on Greenhouse.")).toBeTruthy();
    expect(screen.getByText(/Contoso \(Greenhouse\)/)).toBeTruthy();
  });

  it("says a search is running, and when today's searches are used", async () => {
    serve({
      "GET /api/search": () => status(2, true),
      "GET /api/watchlist": () => json([{ id: "a", name: "Northwind Labs", source: "Greenhouse", failure: null }]),
    });
    render(<Search onProgress={() => {}} onSearching={() => {}} />);
    expect(await screen.findByText(/Searching your Watchlist\. New Matches appear as they're rated\./)).toBeTruthy();
    expect(screen.getByRole("region", { name: "Watchlist" }).textContent).toContain("Searching…");

    cleanup();
    serve({ "GET /api/search": () => status(0), "GET /api/watchlist": () => json([]) });
    render(<Search onProgress={() => {}} onSearching={() => {}} />);
    expect(await screen.findByText(/Today's 5 searches are used\. Search is available again tomorrow\./)).toBeTruthy();
  });

  it("says when a search starts and when it ends, and never fetches the Job Postings itself", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let checks = 0;
    const calls = serve({
      // Running for the first check and the first tick, then done.
      "GET /api/search": () => status(4, (checks += 1) <= 2),
      "GET /api/watchlist": () => json([]),
      "GET /api/job-postings/from/4dayweek.io": () => json({ copies: 0 }),
    });
    const onSearching = vi.fn();
    render(<Search onProgress={() => {}} onSearching={onSearching} />);
    await waitFor(() => expect(onSearching).toHaveBeenLastCalledWith(true));

    await vi.advanceTimersByTimeAsync(POLL_MS);
    expect(onSearching).toHaveBeenLastCalledWith(true);
    await vi.advanceTimersByTimeAsync(POLL_MS);
    await waitFor(() => expect(onSearching).toHaveBeenLastCalledWith(false));
    expect(calls.filter((call) => call.url === "/api/job-postings")).toEqual([]);
    vi.useRealTimers();
  });

  it("adds an employer from a careers URL and explains an unsupported one", async () => {
    let added = false;
    const calls = serve({
      "GET /api/search": () => status(5),
      "GET /api/watchlist": () =>
        json(added ? [{ id: "a", name: "Northwind Labs", source: "Greenhouse", failure: null }] : []),
      "POST /api/watchlist": () => {
        if (calls.at(-1)!.body.includes("smartrecruiters")) {
          return json({ detail: "This careers page isn't supported yet. Supported Sources: Greenhouse, Ashby, Lever, Workable, Recruitee." }, 422);
        }
        added = true;
        return json({ id: "a", name: "Northwind Labs", source: "Greenhouse", failure: null }, 201);
      },
    });
    render(<Search onProgress={() => {}} onSearching={() => {}} />);
    const careers = await screen.findByRole("button", { name: "+ Careers page" });
    expect(careers.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(careers);

    fireEvent.change(screen.getByLabelText("Add employer by careers page URL"), {
      target: { value: "https://jobs.smartrecruiters.com/northwindlabs" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Add to Watchlist" }));
    expect((await screen.findByRole("alert")).textContent).toContain("isn't supported yet");

    fireEvent.change(screen.getByLabelText("Add employer by careers page URL"), {
      target: { value: "https://job-boards.greenhouse.io/northwindlabs" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Add to Watchlist" }));
    expect(await screen.findByText(/Northwind Labs \(Greenhouse\)/)).toBeTruthy();
  });

  it("adds Jobicy as a job feed, then lists it as removable", async () => {
    let added = false;
    const calls = serve({
      "GET /api/search": () => status(5),
      "GET /api/watchlist": () => json(added ? [{ id: "j", name: "Jobicy", source: "Jobicy", failure: null }] : []),
      "POST /api/watchlist/feeds/jobicy": () => {
        added = true;
        return json({ id: "j", name: "Jobicy", source: "Jobicy", failure: null }, 201);
      },
    });
    render(<Search onProgress={() => {}} onSearching={() => {}} />);
    const add = await screen.findByRole("button", { name: "Add Jobicy" });
    expect(add.textContent).toBe("+ Jobicy");
    expect(about("Jobicy")).toBe("Jobicy: remote jobs from many employers");

    fireEvent.click(add);

    expect(await screen.findByRole("button", { name: "Remove Jobicy" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Add Jobicy" })).toBeNull();
    expect(calls.some((c) => c.method === "POST" && c.url === "/api/watchlist/feeds/jobicy")).toBe(true);
  });

  it("removes 4dayweek.io and, when asked, deletes its copies", async () => {
    let watched = true;
    const entry = { id: "f", name: "4dayweek.io", source: "4dayweek.io", failure: null };
    const calls = serve({
      "GET /api/search": () => status(5),
      "GET /api/watchlist": () => json(watched ? [entry] : []),
      "DELETE /api/watchlist/f": () => {
        watched = false;
        return new Response(null, { status: 204 });
      },
      "DELETE /api/job-postings/from/4dayweek.io": () => json({ deleted: 3, kept_for_applications: 1 }),
    });
    render(<Search onProgress={() => {}} onSearching={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: "Remove 4dayweek.io" }));
    expect(about("4dayweek.io")).toBeNull();
    fireEvent.click(
      screen.getByLabelText("Also delete its Job Postings (do this if 4dayweek.io withdraws its licence)"),
    );
    fireEvent.click(screen.getByRole("button", { name: "Remove" }));

    expect((await screen.findByRole("alert")).textContent).toBe(
      "Deleted 3 4dayweek.io Job Postings. 1 with an Application keep only their title, employer and link.",
    );
    // Copies go first, so a failure leaves the entry to remove again.
    expect(calls.filter((c) => c.method === "DELETE").map((c) => c.url)).toEqual([
      "/api/job-postings/from/4dayweek.io",
      "/api/watchlist/f",
    ]);
    await waitFor(() => expect(about("4dayweek.io")).toBe("4dayweek.io: jobs with a 4-day week or shorter hours"));
  });

  it("offers to delete 4dayweek.io copies only while some are held", async () => {
    serve({
      "GET /api/search": () => status(5),
      "GET /api/watchlist": () => json([]),
      "GET /api/job-postings/from/4dayweek.io": () => json({ copies: 0 }),
    });
    render(<Search onProgress={() => {}} onSearching={() => {}} />);

    await waitFor(() => expect(about("4dayweek.io")).toMatch(/jobs with a 4-day week/));
    expect(screen.queryByRole("button", { name: "Delete 4dayweek.io copies" })).toBeNull();
  });

  it("deletes 4dayweek.io copies after its entry is gone, once confirmed", async () => {
    const calls = serve({
      "GET /api/search": () => status(5),
      "GET /api/watchlist": () => json([]),
      "GET /api/job-postings/from/4dayweek.io": () => json({ copies: 2 }),
      "DELETE /api/job-postings/from/4dayweek.io": () => json({ deleted: 2, kept_for_applications: 0 }),
    });
    render(<Search onProgress={() => {}} onSearching={() => {}} />);

    fireEvent.click(await screen.findByRole("button", { name: "Delete 4dayweek.io copies" }));
    expect(calls.some((c) => c.method === "DELETE")).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Yes, delete" }));

    expect((await screen.findByRole("alert")).textContent).toBe("Deleted 2 4dayweek.io Job Postings.");
    expect(screen.queryByRole("button", { name: "Delete 4dayweek.io copies" })).toBeNull();
  });

  it("starts a search and shows the runs left", async () => {
    let runsLeft = 1;
    serve({
      "GET /api/search": () => status(runsLeft),
      "GET /api/watchlist": () => json([]),
      "POST /api/search": () => {
        if (runsLeft === 0) {
          return json({ detail: "Today's 5 searches are used. Search is available again tomorrow." }, 429);
        }
        runsLeft = 0;
        return status(0, true);
      },
    });
    render(<Search onProgress={() => {}} onSearching={() => {}} />);

    fireEvent.click(await screen.findByRole("button", { name: "Search now" }));

    expect(await screen.findByRole("button", { name: "Searching…" })).toBeTruthy();
    expect(screen.getByText("0 of 5 runs left today")).toBeTruthy();
  });
});

import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Search } from "./Search";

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

    render(<Search onProgress={() => {}} />);

    expect(await screen.findByText("3 of 5 runs left today")).toBeTruthy();
    expect(screen.getByText("We couldn't reach Northwind Labs on Greenhouse.")).toBeTruthy();
    expect(screen.getByText(/Contoso \(Greenhouse\)/)).toBeTruthy();
  });

  it("says a search is running, and when today's searches are used", async () => {
    serve({
      "GET /api/search": () => status(2, true),
      "GET /api/watchlist": () => json([{ id: "a", name: "Northwind Labs", source: "Greenhouse", failure: null }]),
    });
    render(<Search onProgress={() => {}} />);
    expect(await screen.findByText(/Searching your Watchlist\. New Matches appear as they're rated\./)).toBeTruthy();

    cleanup();
    serve({ "GET /api/search": () => status(0), "GET /api/watchlist": () => json([]) });
    render(<Search onProgress={() => {}} />);
    expect(await screen.findByText(/Today's 5 searches are used\. Search is available again tomorrow\./)).toBeTruthy();
  });

  it("adds an employer from a careers URL and explains an unsupported one", async () => {
    let added = false;
    const calls = serve({
      "GET /api/search": () => status(5),
      "GET /api/watchlist": () =>
        json(added ? [{ id: "a", name: "Northwind Labs", source: "Greenhouse", failure: null }] : []),
      "POST /api/watchlist": () => {
        if (calls.at(-1)!.body.includes("lever")) {
          return json({ detail: "This careers page isn't supported yet. Supported Sources: Greenhouse." }, 422);
        }
        added = true;
        return json({ id: "a", name: "Northwind Labs", source: "Greenhouse", failure: null }, 201);
      },
    });
    render(<Search onProgress={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: "Add a job source" }));

    fireEvent.change(screen.getByLabelText("Add employer by careers page URL"), {
      target: { value: "https://jobs.lever.co/northwindlabs" },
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
    render(<Search onProgress={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: "Add a job source" }));
    expect(screen.getByText(/Jobicy: remote jobs from many employers/)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Add Jobicy" }));

    expect(await screen.findByRole("button", { name: "Remove Jobicy" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Add Jobicy" })).toBeNull();
    expect(calls.some((c) => c.method === "POST" && c.url === "/api/watchlist/feeds/jobicy")).toBe(true);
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
    render(<Search onProgress={() => {}} />);

    fireEvent.click(await screen.findByRole("button", { name: "Search now" }));

    expect(await screen.findByRole("button", { name: "Searching…" })).toBeTruthy();
    expect(screen.getByText("0 of 5 runs left today")).toBeTruthy();
  });
});

import { act, renderHook, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { fakeApi } from "./test/fakeApi";
import { useResource } from "./useResource";

type Cap = { cap: number };
const LOAD_FAILED = "We couldn't load your cap.";
const SAVE_FAILED = "We couldn't save your cap.";

async function loaded() {
  const hook = renderHook(() => useResource<Cap>("/api/cap", LOAD_FAILED));
  await waitFor(() => expect(hook.result.current.data).toEqual({ cap: 10 }));
  return hook;
}

describe("useResource", () => {
  it("loads the resource on mount", async () => {
    fakeApi({ "GET /api/cap": { cap: 10 } });

    const { result } = await loaded();

    expect(result.current.error).toBe("");
    expect(result.current.busy).toBe(false);
  });

  it("says why when the resource can't be loaded", async () => {
    fakeApi({ "GET /api/cap": new Response("{}", { status: 500 }) });

    const { result } = renderHook(() => useResource<Cap>("/api/cap", LOAD_FAILED));

    await waitFor(() => expect(result.current.error).toBe(LOAD_FAILED));
    expect(result.current.data).toBeNull();
  });

  it("loads it again when asked", async () => {
    const api = fakeApi({ "GET /api/cap": { cap: 10 } });
    const { result } = await loaded();

    api.set("GET /api/cap", { cap: 20 });
    await act(() => result.current.reload());

    expect(result.current.data).toEqual({ cap: 20 });
  });

  it("clears a failure once it loads again", async () => {
    const api = fakeApi({ "GET /api/cap": new Response("{}", { status: 500 }) });
    const { result } = renderHook(() => useResource<Cap>("/api/cap", LOAD_FAILED));
    await waitFor(() => expect(result.current.error).toBe(LOAD_FAILED));

    api.set("GET /api/cap", { cap: 10 });
    await act(async () => {
      expect(await result.current.reload()).toEqual({ cap: 10 });
    });

    expect(result.current.error).toBe("");
    expect(result.current.data).toEqual({ cap: 10 });
  });

  it("leaves the error alone on a quiet reload, as polling does", async () => {
    const api = fakeApi({ "GET /api/cap": { cap: 10 }, "PUT /api/cap": new Response("{}", { status: 500 }) });
    const { result } = await loaded();
    await act(() => result.current.change("PUT", "/api/cap", { cap: 20 }, SAVE_FAILED));

    api.set("GET /api/cap", { cap: 15 });
    await act(() => result.current.reload({ quiet: true }));
    expect(result.current.data).toEqual({ cap: 15 });
    expect(result.current.error).toBe(SAVE_FAILED);

    api.set("PUT /api/cap", { cap: 20 });
    await act(() => result.current.change("PUT", "/api/cap", { cap: 20 }, SAVE_FAILED));
    api.set("GET /api/cap", new Response("{}", { status: 500 }));
    await act(() => result.current.reload({ quiet: true }));
    expect(result.current.error).toBe("");
    expect(result.current.data).toEqual({ cap: 20 });
  });

  it("loads nothing until it has a path, and loads again when the path changes", async () => {
    type Run = { run: number };
    fakeApi({ "GET /api/runs/1": { run: 1 }, "GET /api/runs/2": { run: 2 } });
    const { result, rerender } = renderHook(({ path }) => useResource<Run>(path, LOAD_FAILED), {
      initialProps: { path: null as `/api/${string}` | null },
    });
    // A load would find no answer here and fail, so no error means nothing was loaded.
    await act(async () => {});
    expect(result.current.data).toBeNull();
    expect(result.current.error).toBe("");

    rerender({ path: "/api/runs/1" });
    await waitFor(() => expect(result.current.data).toEqual({ run: 1 }));
    rerender({ path: "/api/runs/2" });
    await waitFor(() => expect(result.current.data).toEqual({ run: 2 }));
  });

  it("never lets a load for an earlier path overwrite the current one", async () => {
    type Run = { run: number };
    let answer: (run: Run) => void = () => {};
    fakeApi({ "GET /api/runs/1": () => new Promise<Run>((resolve) => (answer = resolve)), "GET /api/runs/2": { run: 2 } });
    const { result, rerender } = renderHook(({ path }) => useResource<Run>(path, LOAD_FAILED), {
      initialProps: { path: "/api/runs/1" as `/api/${string}` },
    });
    rerender({ path: "/api/runs/2" });
    await waitFor(() => expect(result.current.data).toEqual({ run: 2 }));

    await act(async () => answer({ run: 1 }));
    expect(result.current.data).toEqual({ run: 2 });
  });

  it("never lets an older load overwrite a change saved after it started", async () => {
    let answer: (cap: Cap) => void = () => {};
    const api = fakeApi({ "GET /api/cap": { cap: 10 }, "PUT /api/cap": { cap: 30 } });
    const { result } = await loaded();
    api.set("GET /api/cap", () => new Promise<Cap>((resolve) => (answer = resolve)));

    let reloading: Promise<unknown> = Promise.resolve();
    act(() => {
      reloading = result.current.reload();
    });
    await act(() => result.current.change("PUT", "/api/cap", { cap: 30 }, SAVE_FAILED));
    await act(async () => {
      answer({ cap: 10 });
      await reloading;
    });

    expect(result.current.data).toEqual({ cap: 30 });
  });

  it("saves a change, shows the reply, and clears an earlier error", async () => {
    const api = fakeApi({ "GET /api/cap": { cap: 10 }, "PUT /api/cap": new Response("{}", { status: 500 }) });
    const { result } = await loaded();
    await act(() => result.current.change("PUT", "/api/cap", { cap: 20 }, SAVE_FAILED));
    expect(result.current.error).toBe(SAVE_FAILED);

    api.set("PUT /api/cap", { cap: 20 });
    let saved: boolean | undefined;
    await act(async () => {
      saved = await result.current.change("PUT", "/api/cap", { cap: 20 }, SAVE_FAILED);
    });

    expect(saved).toBe(true);
    expect(result.current.data).toEqual({ cap: 20 });
    expect(result.current.error).toBe("");
    expect(api.calls.at(-1)).toEqual({ method: "PUT", url: "/api/cap", body: { cap: 20 } });
  });

  it("is busy while a change is being saved", async () => {
    let reply: (cap: Cap) => void = () => {};
    fakeApi({
      "GET /api/cap": { cap: 10 },
      "PUT /api/cap": () => new Promise<Cap>((resolve) => (reply = resolve)),
    });
    const { result } = await loaded();

    let saving: Promise<boolean> = Promise.resolve(true);
    act(() => {
      saving = result.current.change("PUT", "/api/cap", { cap: 20 }, SAVE_FAILED);
    });
    await waitFor(() => expect(result.current.busy).toBe(true));
    await act(async () => {
      reply({ cap: 20 });
      await saving;
    });

    expect(result.current.busy).toBe(false);
  });

  it("keeps the data and resolves false when a change fails", async () => {
    fakeApi({ "GET /api/cap": { cap: 10 }, "PUT /api/cap": new Response("{}", { status: 500 }) });
    const { result } = await loaded();

    let saved: boolean | undefined;
    await act(async () => {
      saved = await result.current.change("PUT", "/api/cap", { cap: 20 }, SAVE_FAILED);
    });

    expect(saved).toBe(false);
    expect(result.current.data).toEqual({ cap: 10 });
    expect(result.current.error).toBe(SAVE_FAILED);
  });

  it("says so when Job Copilot can't be reached, where the screen has its own words for it", async () => {
    fakeApi({
      "GET /api/cap": { cap: 10 },
      "PUT /api/cap": () => {
        throw new TypeError("Failed to fetch");
      },
    });
    const { result } = await loaded();

    await act(() =>
      result.current.change("PUT", "/api/cap", { cap: 20 }, SAVE_FAILED, {
        unreachable: "We couldn't reach Job Copilot. Check it's running.",
      }),
    );
    expect(result.current.error).toBe("We couldn't reach Job Copilot. Check it's running.");

    await act(() => result.current.change("PUT", "/api/cap", { cap: 20 }, SAVE_FAILED));
    expect(result.current.error).toBe(SAVE_FAILED);
  });

  it("keeps the resource up to date from a reply that isn't the resource itself", async () => {
    fakeApi({ "GET /api/cap": { cap: 10 }, "POST /api/cap/double": { doubled: true } });
    const { result } = await loaded();

    await act(() =>
      result.current.change("POST", "/api/cap/double", undefined, SAVE_FAILED, {
        update: (cap) => ({ cap: cap.cap * 2 }),
      }),
    );

    expect(result.current.data).toEqual({ cap: 20 });
  });
});

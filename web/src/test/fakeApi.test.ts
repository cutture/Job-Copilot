import { describe, expect, it } from "vitest";
import { fakeApi } from "./fakeApi";

describe("fakeApi", () => {
  it("answers a route by method and path, and records each call", async () => {
    const api = fakeApi({ "GET /api/profile": { name: "Ada" }, "PUT /api/profile": { saved: true } });

    const got = await fetch("/api/profile");
    await fetch("/api/profile", { method: "PUT", body: JSON.stringify({ name: "Ada" }) });

    expect(await got.json()).toEqual({ name: "Ada" });
    expect(api.calls).toEqual([
      { method: "GET", url: "/api/profile", body: undefined },
      { method: "PUT", url: "/api/profile", body: { name: "Ada" } },
    ]);
  });

  it("answers a route it doesn't know with a 404", async () => {
    fakeApi({ "GET /api/profile": {} });

    expect((await fetch("/api/profile", { method: "DELETE" })).status).toBe(404);
  });

  it("answers with a function or a Response, every time", async () => {
    let n = 0;
    fakeApi({
      "GET /api/count": () => ({ n: ++n }),
      "DELETE /api/evidence/1": new Response(null, { status: 204 }),
    });

    await fetch("/api/count");
    expect(await (await fetch("/api/count")).json()).toEqual({ n: 2 });
    expect((await fetch("/api/evidence/1", { method: "DELETE" })).status).toBe(204);
    expect((await fetch("/api/evidence/1", { method: "DELETE" })).status).toBe(204);
  });

  it("lets a test change a route's answer", async () => {
    const api = fakeApi({ "GET /api/profile": { name: null } });

    api.set("GET /api/profile", { name: "Ada" });

    expect(await (await fetch("/api/profile")).json()).toEqual({ name: "Ada" });
  });

  it("keeps a body that isn't JSON as it was sent", async () => {
    const api = fakeApi({ "POST /api/profile/resume": {}, "POST /api/notes": {} });
    const form = new FormData();

    await fetch("/api/profile/resume", { method: "POST", body: form });
    await fetch("/api/notes", { method: "POST", body: "not json" });

    expect(api.calls.map((call) => call.body)).toEqual([form, "not json"]);
  });

  it("waits for an answer that takes time", async () => {
    fakeApi({ "GET /api/profile": async () => ({ name: "Ada" }) });

    expect(await (await fetch("/api/profile")).json()).toEqual({ name: "Ada" });
  });

  it("answers the banners every page loads quietly, unless a test answers them", async () => {
    fakeApi({ "GET /api/spending": { level: "warning", warning: "Close to the cap." } });

    expect(await (await fetch("/api/evals/status")).json()).toEqual({ failing: false, failing_since: null });
    expect(await (await fetch("/api/spending")).json()).toEqual({ level: "warning", warning: "Close to the cap." });
  });

  it("makes object URLs for downloads", () => {
    fakeApi({});

    expect(URL.createObjectURL(new Blob(["x"]))).toBe("blob:file");
    expect(() => URL.revokeObjectURL("blob:file")).not.toThrow();
    expect(new URL("/api/profile", "http://localhost").pathname).toBe("/api/profile");
  });
});

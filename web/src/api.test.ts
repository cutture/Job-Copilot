import { afterEach, describe, expect, it, vi } from "vitest";
import { download, load, send } from "./api";

function serve(response: Response | (() => never)) {
  const fetchMock = vi.fn(async () => (typeof response === "function" ? response() : response));
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

const failed = (body: unknown, status = 400) => new Response(JSON.stringify(body), { status });

afterEach(() => vi.unstubAllGlobals());

describe("the message of a failed request", () => {
  it("is the server's detail when it's a string", async () => {
    serve(failed({ detail: "That address is already on your Watchlist." }, 409));
    expect(await load("/api/x", "fallback")).toEqual({
      ok: false,
      status: 409,
      message: "That address is already on your Watchlist.",
    });
  });

  it("is a refused field's message, without the validator's prefix", async () => {
    serve(failed({ detail: [{ msg: "Value error, Enter a port from 1 to 65535." }] }, 422));
    expect(await send("PUT", "/api/x", { port: 0 }, "fallback")).toMatchObject({
      status: 422,
      message: "Enter a port from 1 to 65535.",
    });
  });

  it("is the screen's fallback when a field is refused in the validator's own words", async () => {
    serve(failed({ detail: [{ msg: "Input should be greater than 0" }] }, 422));
    expect(await send("PUT", "/api/spending/cap", { monthly_cap_usd: 0 }, "Set a cap.")).toMatchObject({
      message: "Set a cap.",
    });
  });

  it("is the screen's fallback when the server gives only the status's name", async () => {
    serve(failed({ detail: "Not Found" }, 404));
    expect(await send("DELETE", "/api/x", undefined, "We couldn't delete it. Try again.")).toMatchObject({
      status: 404,
      message: "We couldn't delete it. Try again.",
    });
  });

  it("is the screen's fallback when the body says nothing usable", async () => {
    serve(new Response("<html>Bad gateway</html>", { status: 502 }));
    expect(await load("/api/x", "We couldn't load it.")).toEqual({
      ok: false,
      status: 502,
      message: "We couldn't load it.",
    });
  });

  it("is the fallback, with no status, when the API can't be reached", async () => {
    serve(() => {
      throw new TypeError("Failed to fetch");
    });
    expect(await send("POST", "/api/x", undefined, "We couldn't start a search.")).toEqual({
      ok: false,
      status: null,
      message: "We couldn't start a search.",
    });
  });
});

describe("which message wins", () => {
  it("the server's detail wins over the fallback, on every verb", async () => {
    for (const call of [
      () => load("/api/x", "fallback"),
      () => send("POST", "/api/x", undefined, "fallback"),
      () => download("/api/x", "fallback"),
    ]) {
      serve(failed({ detail: "Said by the server." }));
      expect(await call()).toMatchObject({ message: "Said by the server." });
    }
  });

  it("a network failure gives the fallback, on every verb", async () => {
    for (const call of [
      () => load("/api/x", "fallback"),
      () => send("POST", "/api/x", undefined, "fallback"),
      () => download("/api/x", "fallback"),
    ]) {
      serve(() => {
        throw new TypeError("Failed to fetch");
      });
      expect(await call()).toEqual({ ok: false, status: null, message: "fallback" });
    }
  });
});

describe("a request that works", () => {
  it("fails with the fallback when the answer isn't JSON", async () => {
    serve(new Response("<html>Job Copilot</html>"));
    expect(await load("/api/x", "We couldn't load it.")).toEqual({
      ok: false,
      status: 200,
      message: "We couldn't load it.",
    });
  });

  it("gives the parsed body", async () => {
    serve(new Response(JSON.stringify({ copies: 3 })));
    expect(await load<{ copies: number }>("/api/x", "f")).toEqual({ ok: true, data: { copies: 3 } });
  });

  it("gives no data for an empty body", async () => {
    serve(new Response(null, { status: 204 }));
    expect(await send("DELETE", "/api/x", undefined, "f")).toEqual({ ok: true, data: undefined });
  });
});

describe("the arguments sent to fetch", () => {
  it("load passes the path alone", async () => {
    const fetchMock = serve(new Response("[]"));
    await load("/api/watchlist", "f");
    expect(fetchMock.mock.calls[0]).toEqual(["/api/watchlist"]);
  });

  it("send without a body passes only the method", async () => {
    const fetchMock = serve(new Response("{}"));
    await send("POST", "/api/search", undefined, "f");
    expect(fetchMock.mock.calls[0]).toEqual(["/api/search", { method: "POST" }]);
  });

  it("send with an object passes it as JSON", async () => {
    const fetchMock = serve(new Response("{}"));
    await send("PATCH", "/api/evidence/1", { confirmed: true }, "f");
    expect(fetchMock.mock.calls[0]).toEqual([
      "/api/evidence/1",
      { method: "PATCH", headers: { "Content-Type": "application/json" }, body: '{"confirmed":true}' },
    ]);
  });

  it("send with a form passes it as it is, so the browser sets the boundary", async () => {
    const fetchMock = serve(new Response("{}"));
    const body = new FormData();
    await send("POST", "/api/profile/resume", body, "f");
    expect(fetchMock.mock.calls[0]).toEqual(["/api/profile/resume", { method: "POST", body }]);
  });
});

describe("download", () => {
  it("saves the file under the server's file name", async () => {
    vi.stubGlobal("URL", { ...URL, createObjectURL: () => "blob:file", revokeObjectURL: () => {} });
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    const fetchMock = serve(
      new Response("docx", {
        headers: { "Content-Disposition": "attachment; filename*=UTF-8''Resume%20-%20Example.docx" },
      }),
    );

    expect(await download("/api/applications/a/resume.docx?v=2", "f")).toEqual({ ok: true, data: undefined });
    expect(fetchMock.mock.calls[0]).toEqual(["/api/applications/a/resume.docx?v=2"]);
    expect((click.mock.contexts[0] as HTMLAnchorElement).download).toBe("Resume - Example.docx");
    click.mockRestore();
  });

  it("shows why a refused file can't be saved", async () => {
    serve(failed({ detail: "This file didn't pass the ATS check." }, 409));
    expect(await download("/api/applications/a/resume.pdf", "f")).toEqual({
      ok: false,
      status: 409,
      message: "This file didn't pass the ATS check.",
    });
  });
});

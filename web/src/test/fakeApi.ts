// The one fake API every web test answers fetch through.
import { vi } from "vitest";

export type Call = { method: string; url: string; body: unknown };
// A JSON body, a Response, or a function of the call returning either (it may throw).
type Reply = string | number | boolean | null | object;
export type Answer = Reply | ((call: Call) => Reply | Promise<Reply>);

// Routes every page loads, answered quietly unless a test answers them.
const BANNERS: Record<string, Answer> = {
  "GET /api/evals/status": { failing: false, failing_since: null },
  "GET /api/spending": { level: "ok", warning: null },
};

function parsed(body: BodyInit | null | undefined): unknown {
  if (typeof body !== "string") return body ?? undefined;
  try {
    return JSON.parse(body);
  } catch {
    return body;
  }
}

export function fakeApi(routes: Record<string, Answer>) {
  const answers: Record<string, Answer> = { ...BANNERS, ...routes };
  const calls: Call[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      const call = { method: init?.method ?? "GET", url, body: parsed(init?.body) };
      calls.push(call);
      const key = `${call.method} ${url}`;
      if (!(key in answers)) return new Response("{}", { status: 404 });
      const answer = answers[key];
      const reply = typeof answer === "function" ? await answer(call) : answer;
      return reply instanceof Response ? reply.clone() : new Response(JSON.stringify(reply));
    }),
  );
  // jsdom has no object URLs; a subclass keeps URL itself working.
  vi.stubGlobal(
    "URL",
    class extends URL {
      static createObjectURL = () => "blob:file";
      static revokeObjectURL = () => {};
    },
  );
  return {
    calls,
    set(key: string, answer: Answer) {
      answers[key] = answer;
    },
  };
}

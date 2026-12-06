// Every request from the dashboard goes through here, so every failure, including an API that
// can't be reached, comes back as a message the screen can show. Nothing here rejects.

export type ApiResult<T> =
  | { ok: true; data: T }
  | { ok: false; status: number | null; message: string }; // null: no response at all

export type ApiPath = `/api/${string}`;
export type Method = "POST" | "PUT" | "PATCH" | "DELETE";

// What the framework says on its own, which tells the person nothing they can act on.
const REASON_PHRASES = new Set(["Bad Request", "Unauthorized", "Forbidden", "Not Found", "Method Not Allowed"]);

async function message(response: Response, fallback: string): Promise<string> {
  const found = (await response.json().catch(() => null))?.detail;
  if (typeof found === "string") return REASON_PHRASES.has(found) ? fallback : found;
  // A field the app's own check refused says why; the validator's built-in wording
  // ("Input should be greater than 0") doesn't, so the screen's message is shown instead.
  const msg = Array.isArray(found) ? found[0]?.msg : undefined;
  if (typeof msg === "string" && msg.startsWith("Value error, ")) return msg.slice("Value error, ".length);
  return fallback;
}

async function request<T>(
  path: ApiPath,
  init: RequestInit | null,
  fallback: string,
  read: (response: Response) => Promise<T>,
): Promise<ApiResult<T>> {
  const response = await (init ? fetch(path, init) : fetch(path)).catch(() => null);
  if (!response) return { ok: false, status: null, message: fallback };
  if (!response.ok) return { ok: false, status: response.status, message: await message(response, fallback) };
  try {
    return { ok: true, data: await read(response) };
  } catch {
    // An answer that isn't what was asked for, such as an HTML page, is a failure too.
    return { ok: false, status: response.status, message: fallback };
  }
}

async function json<T>(response: Response): Promise<T> {
  const text = await response.text();
  return (text ? JSON.parse(text) : undefined) as T;
}

export const load = <T>(path: ApiPath, fallback: string) => request<T>(path, null, fallback, json<T>);

export function send<T>(
  method: Method,
  path: ApiPath,
  body: unknown,
  fallback: string,
): Promise<ApiResult<T>> {
  const init: RequestInit =
    body === undefined
      ? { method }
      : body instanceof FormData
        ? { method, body }
        : { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  return request<T>(path, init, fallback, json<T>);
}

// Fetched first, so a file the server refuses shows why instead of saving an error page.
export const download = (path: ApiPath, fallback: string) =>
  request<void>(path, null, fallback, async (response) => {
    const name = /filename\*=UTF-8''([^;]+)/.exec(response.headers.get("content-disposition") ?? "");
    const link = document.createElement("a");
    link.href = URL.createObjectURL(await response.blob());
    link.download = name ? decodeURIComponent(name[1]) : (path.split("?")[0].split("/").pop() ?? "");
    document.body.append(link);
    link.click();
    link.remove();
    // Revoked once the browser has taken the file; revoking at once can cancel the download.
    const revoke = URL.revokeObjectURL;
    setTimeout(() => revoke(link.href), 1000);
  });

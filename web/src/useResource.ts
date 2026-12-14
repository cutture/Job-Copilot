import { useCallback, useEffect, useRef, useState } from "react";
import { load, send } from "./api";
import type { ApiPath, Method } from "./api";

type ChangeOptions<T> = {
  // What to say when Job Copilot doesn't answer at all, where the screen has its own words for it.
  unreachable?: string;
  // For a reply that isn't the resource itself: the resource after the change.
  update?: (data: T) => T;
};

// A resource a screen loads and saves changes to, so each screen's loading and errors work the same.
export function useResource<T>(path: ApiPath | null, failureMessage: string) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  // Counts changes, so a load that started before one can't overwrite what it saved.
  const changes = useRef(0);
  // The path shown, so a load for one picked earlier can't overwrite it.
  const shown = useRef(path);
  useEffect(() => {
    shown.current = path;
  }, [path]);

  // A quiet reload, as polling does, leaves the error line alone and tries again next time.
  // It answers with what it loaded, or null, for a screen that acts on the result.
  const reload = useCallback(
    async ({ quiet = false } = {}) => {
      if (!path) return null;
      const started = changes.current;
      const result = await load<T>(path, failureMessage);
      if (started !== changes.current || path !== shown.current) return null;
      if (!quiet) setError(result.ok ? "" : result.message);
      if (!result.ok) return null;
      setData(result.data);
      return result.data;
    },
    [path, failureMessage],
  );

  useEffect(() => {
    reload();
  }, [reload]);

  // True once saved; false on failure, so the screen keeps what was typed.
  async function change(
    method: Method,
    changePath: ApiPath,
    body: unknown,
    changeFailure: string,
    { unreachable, update }: ChangeOptions<T> = {},
  ): Promise<boolean> {
    changes.current += 1;
    setError("");
    setBusy(true);
    const result = await send<unknown>(method, changePath, body, changeFailure);
    setBusy(false);
    if (!result.ok) {
      setError(result.status === null && unreachable ? unreachable : result.message);
      return false;
    }
    setData((current) => (update ? current && update(current) : (result.data as T)));
    return true;
  }

  return { data, error, busy, reload, change };
}

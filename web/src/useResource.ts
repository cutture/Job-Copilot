import { useCallback, useEffect, useRef, useState } from "react";
import { load, send } from "./api";
import type { ApiPath, Method } from "./api";

type ChangeOptions<T> = {
  // What to say when Job Copilot doesn't answer at all, where the screen has its own words for it.
  unreachable?: string;
  // For a reply that isn't the resource itself: the resource after the change.
  update?: (data: T) => T;
};

// A resource a screen loads on mount and saves changes to, with its error and busy state. With no
// path yet, it loads nothing; when the path changes, it loads the new one.
export function useResource<T>(path: ApiPath | null, failureMessage: string) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  // Counts changes, so a load that started before one can't overwrite what it saved.
  const changes = useRef(0);

  // A quiet reload, as polling does, leaves the error line alone and tries again next time.
  const reload = useCallback(
    async ({ quiet = false } = {}) => {
      if (!path) return;
      const started = changes.current;
      const result = await load<T>(path, failureMessage);
      if (started !== changes.current) return;
      if (result.ok) setData(result.data);
      if (!quiet) setError(result.ok ? "" : result.message);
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

import { useCallback, useEffect, useState } from "react";
import { load, send } from "./api";
import type { ApiPath, Method } from "./api";

type ChangeOptions<T> = {
  // What to say when Job Copilot doesn't answer at all, where the screen has its own words for it.
  unreachable?: string;
  // For a reply that isn't the resource itself: the resource after the change.
  update?: (reply: unknown, data: T) => T;
};

// A resource a screen loads on mount and saves changes to, with its error and busy state.
export function useResource<T>(path: ApiPath, failureMessage: string) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const reload = useCallback(async () => {
    const result = await load<T>(path, failureMessage);
    if (result.ok) setData(result.data);
    else setError(result.message);
  }, [path, failureMessage]);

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
    setError("");
    setBusy(true);
    const result = await send<unknown>(method, changePath, body, changeFailure);
    setBusy(false);
    if (!result.ok) {
      setError(result.status === null && unreachable ? unreachable : result.message);
      return false;
    }
    setData((current) => (update ? current && update(result.data, current) : (result.data as T)));
    return true;
  }

  return { data, error, busy, reload, change };
}

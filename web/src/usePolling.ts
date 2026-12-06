import { useEffect, useRef } from "react";

export const REFRESH_MS = 2000;

// Refreshes a screen while its work is under way: never two at once, on through a failed
// refresh (the next tick tries again), and stopped when the work is done or the screen closes.
export function usePolling(active: boolean, refresh: () => Promise<unknown>) {
  const latest = useRef(refresh);
  useEffect(() => {
    latest.current = refresh;
  });

  useEffect(() => {
    if (!active) return;
    let running = false;
    const timer = setInterval(() => {
      if (running) return;
      running = true;
      latest
        .current()
        .catch(() => {})
        .finally(() => (running = false));
    }, REFRESH_MS);
    return () => clearInterval(timer);
  }, [active]);
}

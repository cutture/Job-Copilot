import { useEffect, useRef } from "react";

export const POLL_MS = 2000;

// Reloads a screen while its work is under way: never two at once, on through a failed
// reload (the next tick tries again), and stopped when the work is done or the screen closes.
export function usePolling(active: boolean, reload: () => Promise<unknown>) {
  const latest = useRef(reload);
  // Kept across the work stopping and starting again, so a reload still out isn't joined by another.
  const running = useRef(false);
  useEffect(() => {
    latest.current = reload;
  });

  useEffect(() => {
    if (!active) return;
    const timer = setInterval(() => {
      if (running.current) return;
      running.current = true;
      latest
        .current()
        .catch(() => {})
        .finally(() => (running.current = false));
    }, POLL_MS);
    return () => clearInterval(timer);
  }, [active]);
}

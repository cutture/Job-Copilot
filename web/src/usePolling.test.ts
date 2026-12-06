import { renderHook } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { POLL_MS, usePolling } from "./usePolling";

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

const tick = () => vi.advanceTimersByTimeAsync(POLL_MS);

it("reloades only while work is under way", async () => {
  const reload = vi.fn(async () => {});
  const { rerender } = renderHook(({ active }) => usePolling(active, reload), { initialProps: { active: false } });
  await tick();
  expect(reload).not.toHaveBeenCalled();

  rerender({ active: true });
  await tick();
  await tick();
  expect(reload).toHaveBeenCalledTimes(2);

  rerender({ active: false });
  await tick();
  expect(reload).toHaveBeenCalledTimes(2);
});

it("never starts a reload while the previous one is still running", async () => {
  let finish = () => {};
  const reload = vi.fn(() => new Promise<void>((resolve) => (finish = resolve)));
  renderHook(() => usePolling(true, reload));

  await tick();
  await tick();
  await tick();
  expect(reload).toHaveBeenCalledTimes(1);

  finish();
  await tick();
  expect(reload).toHaveBeenCalledTimes(2);
});

it("doesn't start a second reload when the work stops and starts while one is still running", async () => {
  let finish = () => {};
  const reload = vi.fn(() => new Promise<void>((resolve) => (finish = resolve)));
  const { rerender } = renderHook(({ active }) => usePolling(active, reload), { initialProps: { active: true } });
  await tick();
  rerender({ active: false });
  rerender({ active: true });
  await tick();
  expect(reload).toHaveBeenCalledTimes(1);

  finish();
  await tick();
  expect(reload).toHaveBeenCalledTimes(2);
});

it("keeps going after a failed reload", async () => {
  const reload = vi.fn(async () => {
    throw new Error("unreachable");
  });
  renderHook(() => usePolling(true, reload));
  await tick();
  await tick();
  expect(reload).toHaveBeenCalledTimes(2);
});

it("stops when the screen closes", async () => {
  const reload = vi.fn(async () => {});
  const { unmount } = renderHook(() => usePolling(true, reload));
  await tick();
  unmount();
  await tick();
  expect(reload).toHaveBeenCalledTimes(1);
});

it("uses the latest reload without restarting the clock", async () => {
  const first = vi.fn(async () => {});
  const second = vi.fn(async () => {});
  const { rerender } = renderHook(({ reload }) => usePolling(true, reload), { initialProps: { reload: first } });
  await vi.advanceTimersByTimeAsync(POLL_MS / 2);
  rerender({ reload: second });
  await vi.advanceTimersByTimeAsync(POLL_MS / 2);
  expect(first).not.toHaveBeenCalled();
  expect(second).toHaveBeenCalledTimes(1);
});

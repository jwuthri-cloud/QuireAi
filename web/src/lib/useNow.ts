/**
 * The time now, read again at a fixed pace: for text that says how long ago something was, or for how
 * long something has run. One timer for each pace, shared by the whole page, and only while something
 * on the page reads it.
 */

import { useCallback, useSyncExternalStore } from "react";

interface Clock {
  now: number;
  readonly listeners: Set<() => void>;
  timer: ReturnType<typeof setInterval> | null;
}

const clocks = new Map<number, Clock>();

function clockOf(everyMs: number): Clock {
  let clock = clocks.get(everyMs);
  if (clock === undefined) {
    clock = { now: Date.now(), listeners: new Set(), timer: null };
    clocks.set(everyMs, clock);
  }
  return clock;
}

/** Unix milliseconds, as of the last tick: at most `everyMs` old. */
export function useNow(everyMs: number): number {
  const clock = clockOf(everyMs);
  const subscribe = useCallback(
    (listener: () => void) => {
      clock.listeners.add(listener);
      if (clock.timer === null) {
        clock.now = Date.now(); // the clock stood still while nothing read it
        clock.timer = setInterval(() => {
          clock.now = Date.now();
          for (const told of clock.listeners) told();
        }, everyMs);
      }
      return () => {
        clock.listeners.delete(listener);
        if (clock.listeners.size === 0 && clock.timer !== null) {
          clearInterval(clock.timer);
          clock.timer = null;
        }
      };
    },
    [clock, everyMs],
  );
  const read = () => clock.now;
  return useSyncExternalStore(subscribe, read, read);
}

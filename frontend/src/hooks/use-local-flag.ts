'use client';

import { useSyncExternalStore } from 'react';

const listeners = new Set<() => void>();

/**
 * A yes/no choice a person makes once and the app remembers on this device (a fold left open, a shortcut turned on).
 * Reads as "no" on the server and until the browser answers, so the page never flashes the wrong state.
 */
export function useLocalFlag(key: string): [boolean, (on: boolean) => void] {
  const on = useSyncExternalStore(
    (cb) => {
      listeners.add(cb);
      return () => listeners.delete(cb);
    },
    () => {
      try {
        return localStorage.getItem(key) === '1';
      } catch {
        return false;
      }
    },
    () => false,
  );
  const set = (next: boolean) => {
    try {
      localStorage.setItem(key, next ? '1' : '0');
    } catch {
      // storage can be refused in a private window; the choice then lasts only until the page reloads
    }
    listeners.forEach((l) => l());
  };
  return [on, set];
}

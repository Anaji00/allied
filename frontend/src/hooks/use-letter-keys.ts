'use client';

import { useSyncExternalStore } from 'react';

const KEY = 'allied.letterKeys';
const listeners = new Set<() => void>();

const read = () => {
  try {
    return localStorage.getItem(KEY) === 'on';
  } catch {
    return false;
  }
};

/**
 * Single-letter shortcuts (J, K, E, H, N, /, space) are OFF unless a person turns them on in the shortcuts list, so typing on a page
 * never moves the list, takes an action or jumps to another screen. Arrow keys and Escape always work.
 */
export function useLetterKeys(): [boolean, (on: boolean) => void] {
  const on = useSyncExternalStore(
    (cb) => {
      listeners.add(cb);
      return () => listeners.delete(cb);
    },
    read,
    () => false,
  );
  const set = (next: boolean) => {
    try {
      localStorage.setItem(KEY, next ? 'on' : 'off');
    } catch {
      // storage can be refused in a private window; the choice then lasts until the page reloads only through the listeners
    }
    listeners.forEach((l) => l());
  };
  return [on, set];
}

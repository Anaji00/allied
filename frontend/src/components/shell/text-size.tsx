'use client';

import { useEffect } from 'react';
import { Type } from 'lucide-react';
import { DropdownMenuItem } from '@/components/ui/dropdown-menu';
import { T } from '@/components/t';

const KEY = 'allied.bigText';
const apply = (big: boolean) => {
  document.documentElement.style.fontSize = big ? '112.5%' : '';
};

/** Remembers "Bigger text" for this browser and applies it on every page. */
export function useBigTextOnLoad() {
  useEffect(() => {
    apply(localStorage.getItem(KEY) === '1');
  }, []);
}

/** One plain switch in the account menu: every size on the screen grows together. */
export function BigTextItem() {
  const big = typeof window !== 'undefined' && localStorage.getItem(KEY) === '1';
  return (
    <DropdownMenuItem
      onClick={() => {
        const next = !(localStorage.getItem(KEY) === '1');
        if (next) localStorage.setItem(KEY, '1');
        else localStorage.removeItem(KEY);
        apply(next);
      }}
    >
      <Type /> <T>{big ? 'Normal text size' : 'Bigger text'}</T>
    </DropdownMenuItem>
  );
}

'use client';

import { useEffect, useState } from 'react';
import Link from 'next/link';
import { Check } from 'lucide-react';
import { FIRST_DAY_EVENT, FIRST_DAY_KEY, readFirstDay } from '@/lib/firstday';
import { T } from '@/components/t';
import { cn } from '@/lib/utils';

const KEY = FIRST_DAY_KEY;
const STEPS: { id: string; title: string; how: string; href: string; go: string }[] = [
  {
    id: 'today',
    title: 'Look at Today',
    how: 'It is the list of what is waiting on you. When it is empty, you are caught up.',
    href: '/inbox',
    go: 'Open Today',
  },
  {
    id: 'job',
    title: 'Open a job',
    how: 'The steps list shows what is done and what is ready, each with one button. Do the first ready one.',
    href: '/jobs',
    go: 'Open the jobs',
  },
  {
    id: 'search',
    title: 'Find anything',
    how: 'Tap the search box at the top and type a customer, a job, a PO number, a part or an email.',
    href: '/inbox',
    go: 'Back to Today',
  },
  {
    id: 'edit',
    title: 'Change something in place',
    how: 'On a job, click a value under “Details”, type, and press Enter. It saves by itself.',
    href: '/jobs',
    go: 'Open the jobs',
  },
  {
    id: 'ask',
    title: 'Ask the assistant',
    how: 'Tap Ask and say what you want, like “chase Zibo about PO 8991”. It writes a draft. You read it and press the button.',
    href: '/inbox',
    go: 'Back to Today',
  },
];

const read = (): string[] => {
  try {
    const v = JSON.parse(localStorage.getItem(KEY) ?? '[]');
    return Array.isArray(v) ? v.filter((x) => typeof x === 'string') : [];
  } catch {
    return [];
  }
};

/** Five small things to try on the first day. Tick each when done; the ticks stay in this browser. */
export function FirstDay() {
  const [done, setDone] = useState<string[]>(() => read());
  // Steps tick themselves when the person does them elsewhere in the app.
  useEffect(() => {
    const sync = () => setDone(readFirstDay());
    window.addEventListener(FIRST_DAY_EVENT, sync);
    return () => window.removeEventListener(FIRST_DAY_EVENT, sync);
  }, []);
  const toggle = (id: string) => {
    const next = done.includes(id) ? done.filter((d) => d !== id) : [...done, id];
    setDone(next);
    try {
      localStorage.setItem(KEY, JSON.stringify(next));
    } catch {
      // A private window refuses storage; the ticks last until the page is closed.
    }
  };
  const left = STEPS.filter((s) => !done.includes(s.id)).length;
  return (
    <details open={left > 0} className="rounded-lg border bg-card p-4" aria-label="Your first day">
      <summary className="cursor-pointer text-sm font-semibold">
        <T>Your first day</T>{' '}
        <span className="font-normal text-muted-foreground">{left === 0 ? <T>(all done)</T> : `(${left} to go)`}</span>
      </summary>
      <ol className="mt-2 grid gap-2">
        {STEPS.map((s) => {
          const on = done.includes(s.id);
          return (
            <li key={s.id} className="flex flex-wrap items-start gap-3 text-[13px]">
              <button
                type="button"
                role="checkbox"
                aria-checked={on}
                aria-label={`${s.title}: ${on ? 'done' : 'not done yet'}`}
                onClick={() => toggle(s.id)}
                className={cn('mt-0.5 grid size-6 shrink-0 place-items-center rounded-full border', on && 'border-ok bg-ok-soft text-ok')}
              >
                {on && <Check className="size-3.5" aria-hidden />}
              </button>
              <span className="grid min-w-0 flex-1 gap-0.5">
                <span className={cn('font-medium', on && 'text-muted-foreground line-through')}>
                  <T>{s.title}</T>
                </span>
                <span className="text-xs text-muted-foreground">
                  <T>{s.how}</T>
                </span>
              </span>
              <Link href={s.href} className="text-xs underline underline-offset-2">
                <T>{s.go}</T>
              </Link>
            </li>
          );
        })}
      </ol>
    </details>
  );
}

'use client';

import { useState } from 'react';
import Link from 'next/link';
import { useQuery } from '@tanstack/react-query';
import { Loader2, Search } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { useAuth } from '@/context/AuthContext';
import { authFetch } from '@/lib/api';
import { pageLink } from '@/lib/links';
import { ago } from '@/lib/format';

async function get<T>(path: string): Promise<T | null> {
  const res = await authFetch(path, { cache: 'no-store' }).catch(() => null);
  return res?.ok ? ((await res.json().catch(() => null)) as T | null) : null;
}

/* ------------------------------------------------------------------ B1: the secretary's day on one card */

type DaySection = { key: string; label: string; count: number; items: Record<string, unknown>[]; link: string };
const DAY_LINK: Record<string, string> = {
  mail: '/secretary/mail',
  owe: '/inbox?list=others',
  after: '/logistics',
  quiet_quotes: '/orders?tab=rfqs',
  drafts: '/secretary/mail?filter=drafts',
};
const FIELDS = ['subject', 'from', 'who', 'what', 'reference', 'number', 'customer', 'to', 'next', 'why'];
const line = (it: Record<string, unknown>) =>
  FIELDS.map((k) => it[k])
    .filter((v) => typeof v === 'string' && v)
    .slice(0, 3)
    .join(' · ') || 'Open it to see';
const when = (it: Record<string, unknown>) =>
  typeof it.days_quiet === 'number'
    ? `${it.days_quiet} days quiet`
    : typeof it.days === 'number'
      ? `${it.days} days since delivery`
      : typeof it.age === 'string'
        ? it.age
        : '';

/** The day's work on one card: mail to answer, who owes us, after delivery, quiet quotes, drafts waiting. Each kind has one button; kinds with nothing in them are left out. */
export function SecretaryDay() {
  const { hasRole } = useAuth();
  const q = useQuery({
    queryKey: ['secretary-day'],
    enabled: hasRole('OPERATOR'),
    retry: false,
    refetchInterval: 120_000,
    queryFn: () => get<{ sections: DaySection[]; total: number }>('/api/v1/secretary/day'),
  });
  const sections = (q.data?.sections ?? []).filter((s) => s.count > 0);
  if (!hasRole('OPERATOR') || sections.length === 0) return null;
  return (
    <section className="grid gap-3 rounded-lg border bg-card p-4" aria-label="Your day at a glance">
      <h2 className="text-sm font-semibold">
        Your day at a glance <span className="font-normal text-muted-foreground">({q.data!.total} things)</span>
      </h2>
      <ul className="grid gap-3 md:grid-cols-2">
        {sections.map((s) => (
          <li key={s.key} className="grid content-start gap-1 rounded-md border p-3 text-[13px]">
            <div className="flex items-center gap-2">
              <span className="font-medium">{s.label}</span>
              <span className="rounded-full bg-muted px-2 py-0.5 text-xs tabular-nums">{s.count}</span>
              <Link href={pageLink(DAY_LINK[s.key] ?? s.link)} className="ml-auto text-xs underline underline-offset-2">
                Open
              </Link>
            </div>
            <ul className="grid gap-0.5 text-xs text-muted-foreground">
              {s.items.slice(0, 3).map((it, i) => (
                <li key={i} className="truncate">
                  {line(it)}
                  {when(it) && <span className="ml-1.5">({when(it)})</span>}
                </li>
              ))}
              {s.count > 3 && <li>and {s.count - 3} more</li>}
            </ul>
          </li>
        ))}
      </ul>
    </section>
  );
}

/* ------------------------------------------------------------------ B2: where is a customer's order */

type Match = { customer: string; customer_po_number?: string; sales_order_number?: string; status?: string; text: string };

/** Type a customer's PO number, our order number or their name, and read one plain answer to say on the phone. No prices. */
export function CustomerStatus() {
  const { hasRole } = useAuth();
  const [text, setText] = useState('');
  const [asked, setAsked] = useState('');
  const q = useQuery({
    queryKey: ['status-customer', asked],
    enabled: asked.length >= 2 && hasRole('OPERATOR'),
    retry: false,
    queryFn: () => get<{ matches: Match[]; note?: string }>(`/api/v1/status/customer?q=${encodeURIComponent(asked)}&limit=10`),
  });
  if (!hasRole('OPERATOR')) return null;
  return (
    <section className="grid gap-2 rounded-lg border bg-card p-4" aria-label="Where is a customer’s order">
      <h2 className="text-sm font-semibold">Where is a customer’s order?</h2>
      <form
        className="flex flex-wrap items-center gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          setAsked(text.trim());
        }}
      >
        <Input
          className="max-w-xs"
          aria-label="Their PO number, our order number, or their name"
          placeholder="Their PO number, our order number, or their name"
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
        <Button type="submit" size="sm" disabled={text.trim().length < 2 || q.isFetching}>
          {q.isFetching ? <Loader2 className="animate-spin" /> : <Search />} Find it
        </Button>
      </form>
      {asked && !q.isFetching && !q.data && <p className="text-xs text-muted-foreground">The look-up isn’t available right now.</p>}
      {q.data && (
        <div className="grid gap-2 text-[13px]">
          {q.data.matches.length === 0 && <p className="text-muted-foreground">{q.data.note || 'Nothing was found for that.'}</p>}
          {q.data.matches.map((m, i) => (
            <div key={`${m.sales_order_number}-${i}`} className="rounded-md border p-3">
              <p className="text-xs text-muted-foreground">
                {m.customer} · their PO {m.customer_po_number || '–'} · our order {m.sales_order_number || '–'}
              </p>
              <p>{m.text}</p>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}

/* ------------------------------------------------------------------ B3: what changed since I last looked */

const SEEN = 'allied.changes.seen';
const readSeen = () => {
  try {
    return localStorage.getItem(SEEN);
  } catch {
    return null;
  }
};

type Changes = { since: string; count: number; items: { at: string; who: string; text: string; link?: string | null }[] };

/** A quiet line: how many things changed since you last looked, and one press to read them. Pressing "Got it" starts the count again from now. */
export function WhatChanged() {
  const { hasRole } = useAuth();
  const [seen, setSeen] = useState<string | null>(() => readSeen());
  const [open, setOpen] = useState(false);
  const q = useQuery({
    queryKey: ['changes', seen],
    enabled: hasRole('OPERATOR'),
    retry: false,
    queryFn: () => get<Changes>(`/api/v1/changes${seen ? `?since=${encodeURIComponent(seen)}` : ''}`),
  });
  if (!hasRole('OPERATOR') || !q.data || q.data.count === 0) return null;
  const gotIt = () => {
    const now = new Date().toISOString();
    try {
      localStorage.setItem(SEEN, now);
    } catch {
      // Private windows refuse storage; the count then falls back to the last day.
    }
    setSeen(now);
    setOpen(false);
  };
  return (
    <section className="grid gap-2 rounded-lg border bg-card px-4 py-3" aria-label="What changed since you last looked">
      <div className="flex flex-wrap items-center gap-2 text-[13px]">
        <span className="font-medium">
          {q.data.count} thing{q.data.count === 1 ? '' : 's'} changed {seen ? 'since you last looked' : 'in the last day'}
        </span>
        <Button size="xs" variant="outline" aria-expanded={open} onClick={() => setOpen(!open)}>
          {open ? 'Hide them' : 'Read them'}
        </Button>
        <Button size="xs" variant="ghost" className="ml-auto" onClick={gotIt}>
          Got it
        </Button>
      </div>
      {open && (
        <ul className="grid divide-y rounded-md border text-[13px]">
          {q.data.items.slice(0, 20).map((c, i) => (
            <li key={i} className="flex flex-wrap items-baseline gap-x-3 px-3 py-1.5">
              <span>{c.text}</span>
              <span className="ml-auto text-xs text-muted-foreground">{ago(c.at)}</span>
              {c.link && (
                <Link href={pageLink(c.link)} className="text-xs underline underline-offset-2">
                  Open
                </Link>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

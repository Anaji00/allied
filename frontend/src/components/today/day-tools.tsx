'use client';

import { needsAddress } from '@/lib/needs-address';
import { useState } from 'react';
import Link from 'next/link';
import { useQuery } from '@tanstack/react-query';
import { Loader2, Search } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { useAuth } from '@/context/AuthContext';
import { authFetch } from '@/lib/api';
import { pageLink } from '@/lib/links';
import { ago, date } from '@/lib/format';
import { itemKey, useNeedsYouKeys, useWaitingKeys } from './dedupe';
import { T } from '@/components/t';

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
    <section className="grid gap-3 rounded-lg border bg-card p-4" aria-label="Also on your plate">
      <h2 className="text-sm font-semibold">
        <T>Also on your plate</T>{' '}
        <span className="font-normal text-muted-foreground">
          ({q.data!.total} {q.data!.total === 1 ? 'thing' : 'things'}, mostly waiting on others)
        </span>
      </h2>
      <ul className="grid gap-3 md:grid-cols-2">
        {sections.map((s) => (
          <li key={s.key} className="grid content-start gap-1 rounded-md border p-3 text-[13px]">
            <div className="flex items-center gap-2">
              <span className="font-medium">{s.label}</span>
              <span className="rounded-full bg-muted px-2 py-0.5 text-xs tabular-nums">{s.count}</span>
              <Link href={pageLink(DAY_LINK[s.key] ?? s.link)} className="ml-auto text-xs underline underline-offset-2">
                <T>Open</T>
              </Link>
            </div>
            <ul className="grid gap-0.5 text-xs text-muted-foreground">
              {s.items.slice(0, 3).map((it, i) => (
                <li key={i} className="truncate">
                  {line(it)}
                  {when(it) && <span className="ml-1.5"> ({when(it)})</span>}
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

type Match = {
  headline?: string;
  expected_on?: string | null;
  tell_customer?: { label: string; method: string; path: string } | null;
  customer: string;
  customer_po_number?: string;
  sales_order_number?: string;
  status?: string;
  status_word?: string | null;
  stage?: string | null;
  who_has_it?: string | null;
  next_date?: string | null;
  next_date_label?: string | null;
  text: string;
};

/** Makes a customer-blind DRAFT of this status. It goes nowhere until a person approves it in Email. */
function TellCustomer({ a }: { a: { label: string; method: string; path: string } }) {
  const [busy, setBusy] = useState(false);
  const [needs, setNeeds] = useState<string | null>(null);
  const [email, setEmail] = useState('');
  const [name, setName] = useState('');
  const [askName, setAskName] = useState(false);
  async function go(address?: string, who?: string) {
    setBusy(true);
    const res = await authFetch(a.path, {
      method: a.method,
      headers: address ? { 'Content-Type': 'application/json' } : undefined,
      // Pressing the button is the OK: the server saves them as the quote contact and drafts the note, nothing is sent.
      body: address ? JSON.stringify({ email: address, name: who || undefined, confirm: true }) : undefined,
    }).catch(() => null);
    const out = (await res?.json().catch(() => null)) as {
      drafted?: boolean;
      needs_address?: boolean;
      action?: { path: string };
      message?: string;
      detail?: unknown;
    } | null;
    if (out?.action) setAskName(/quote-contact/.test(out.action.path));
    setBusy(false);
    const text = typeof out?.detail === 'string' ? out.detail : (out?.message ?? '');
    // No address on file: ask for it right here instead of sending the person elsewhere.
    if (needsAddress(out, Boolean(res?.ok), text)) {
      setNeeds(text || 'Who should it go to? Type the customer’s email address.');
      return;
    }
    if (!res?.ok) return toast.error('The reply was not drafted', { description: text || undefined });
    setNeeds(null);
    toast.success('Reply drafted', { description: 'It is in Email, waiting for your OK. Nothing was sent.' });
  }
  if (needs)
    return (
      <form
        className="grid gap-1.5 pt-1.5"
        onSubmit={(e) => {
          e.preventDefault();
          if (!email.includes('@')) return;
          void go(email.trim(), name.trim());
        }}
      >
        <p className="text-xs text-muted-foreground">{needs}</p>
        <div className="flex gap-2">
          {askName && <Input placeholder="Their name" value={name} onChange={(e) => setName(e.target.value)} />}
          <Input type="email" autoFocus placeholder="name@customer.com" value={email} onChange={(e) => setEmail(e.target.value)} />
          <Button size="xs" type="submit" disabled={busy || !email.includes('@')}>
            Save this address and draft the note
          </Button>
        </div>
      </form>
    );
  return (
    <div className="pt-1.5">
      <Button size="xs" variant="outline" disabled={busy} onClick={() => void go()}>
        {a.label || 'Reply to the customer'}
      </Button>
    </div>
  );
}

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
  // The order lookup only knows orders. When it finds none, the same words are tried on the whole app so a quote request or a job is not "nothing".
  const wider = useQuery({
    queryKey: ['status-customer', 'wider', asked],
    enabled: asked.length >= 2 && hasRole('OPERATOR') && q.isSuccess && (q.data?.matches.length ?? 0) === 0,
    retry: false,
    queryFn: () =>
      get<{ groups: { type: string; label: string; hits: { title: string; ref: string; link?: string; sub?: string }[] }[] }>(
        `/api/v1/search?q=${encodeURIComponent(asked)}&limit=5`,
      ),
  });
  const found = (wider.data?.groups ?? []).filter((g) => ['job', 'rfq', 'customer'].includes(g.type) && g.hits.length > 0);
  if (!hasRole('OPERATOR')) return null;
  return (
    <section className="grid gap-2 rounded-lg border bg-card px-3 py-2.5" aria-label="Where is a customer’s order">
      <form
        className="flex flex-wrap items-center gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          setAsked(text.trim());
        }}
      >
        <label htmlFor="quick-order-lookup" className="text-xs font-semibold whitespace-nowrap">
          <T>Where is a customer’s order?</T>
        </label>
        <Input
          id="quick-order-lookup"
          className="h-8 w-full sm:w-80"
          aria-label="Customer PO, order number, or company name"
          placeholder="Customer PO, order #, or company name"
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
          {q.data.matches.length === 0 && (
            <div className="grid gap-1">
              <p className="text-muted-foreground">
                {found.length ? 'No order yet for that, but these were found:' : q.data.note || 'Nothing was found for that.'}
              </p>
              {found.map((g) =>
                g.hits.map((h) => (
                  <Link key={`${g.type}-${h.ref}`} href={pageLink(h.link ?? '/jobs')} className="text-[13px] underline underline-offset-2">
                    {g.label}: {h.title}
                    {h.sub ? ` · ${h.sub}` : ''}
                  </Link>
                )),
              )}
            </div>
          )}
          {q.data.matches.map((m, i) => (
            <div key={`${m.sales_order_number}-${i}`} className="rounded-md border p-3">
              <p className="text-xs text-muted-foreground">
                {m.customer} · their PO {m.customer_po_number || '–'} · our order {m.sales_order_number || '–'}
              </p>
              {(m.status_word || m.stage) && (
                <p className="font-medium">
                  {[m.status_word, m.stage && m.stage !== m.status_word ? m.stage : null].filter(Boolean).join(' · ')}
                  {m.who_has_it ? (
                    <span className="font-normal text-muted-foreground">
                      {' '}
                      · {/^(on its way|in transit|delivered|shipped)/i.test(m.who_has_it) ? m.who_has_it : `with ${m.who_has_it}`}
                    </span>
                  ) : null}
                  {m.next_date ? (
                    <span className="font-normal text-muted-foreground">
                      {' '}
                      · {m.next_date_label ?? 'next date'} {date(m.next_date)}
                    </span>
                  ) : null}
                </p>
              )}
              <p>{m.headline ?? m.text}</p>
              <div className="flex flex-wrap items-center gap-2 pt-1.5">
                {m.sales_order_number && (
                  <Link
                    href={`/orders?order=${encodeURIComponent(m.sales_order_number)}`}
                    className="inline-flex h-7 items-center rounded-md border px-2.5 text-xs font-medium hover:bg-muted"
                  >
                    Open order {m.sales_order_number}
                  </Link>
                )}
                {m.tell_customer && hasRole('OPERATOR') && <TellCustomer a={m.tell_customer} />}
              </div>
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
  const needs = useNeedsYouKeys();
  const waiting = useWaitingKeys(needs);
  const { hasRole } = useAuth();
  const [seen, setSeen] = useState<string | null>(() => readSeen());
  const [open, setOpen] = useState(false);
  const q = useQuery({
    queryKey: ['changes', seen],
    enabled: hasRole('OPERATOR'),
    retry: false,
    queryFn: () => get<Changes>(`/api/v1/changes${seen ? `?since=${encodeURIComponent(seen)}` : ''}`),
  });
  // One fact appears once on Today: a change to something already shown on Needs you or Waiting on others is left out here.
  const items = (q.data?.items ?? []).filter((c) => {
    const k = itemKey(c.link);
    return !k || !(needs.has(k) || waiting.has(k));
  });
  if (!hasRole('OPERATOR') || !q.data || items.length === 0) return null;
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
          {items.length} thing{items.length === 1 ? '' : 's'} changed {seen ? 'since you last looked' : 'in the last day'}
        </span>
        <Button size="xs" variant="outline" aria-expanded={open} onClick={() => setOpen(!open)}>
          {open ? 'Hide them' : <T>Read them</T>}
        </Button>
        <Button size="xs" variant="ghost" className="ml-auto" onClick={gotIt}>
          <T>Got it</T>
        </Button>
      </div>
      {open && (
        <ul className="grid divide-y rounded-md border text-[13px]">
          {items.slice(0, 20).map((c, i) => (
            <li key={i} className="flex flex-wrap items-baseline gap-x-3 px-3 py-1.5">
              <span>{c.text}</span>
              <span className="ml-auto text-xs text-muted-foreground">{ago(c.at)}</span>
              {c.link && (
                <Link href={pageLink(c.link)} className="text-xs underline underline-offset-2">
                  <T>Open</T>
                </Link>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

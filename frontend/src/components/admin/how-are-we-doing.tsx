'use client';

import { useState } from 'react';
import Link from 'next/link';
import { useQuery } from '@tanstack/react-query';
import { useAuth } from '@/context/AuthContext';
import { authFetch } from '@/lib/api';
import { refreshLog } from '@/lib/authlog';
import { CashPerJob, UnbilledQueue } from './money-views';
import { TidyUp } from './tidy-up';
import { SuggestionCard } from '@/components/ai/suggestion-card';
import { fetchVendorJobs } from '@/lib/opsApi';
import { pageLink } from '@/lib/links';
import { cn } from '@/lib/utils';

type Tone = 'ok' | 'warn' | 'bad';
type Attention = {
  quiet_shipments?: { count: number };
  payments_due?: { count: number } | null;
  gates_waiting?: { count: number };
  drafts_waiting?: number;
  backups?: { state?: string; text?: string };
};
type AutoLink = { key: string; label?: string; live: boolean; detail?: string };

async function getJson<T>(path: string): Promise<T | null> {
  const res = await authFetch(path, { cache: 'no-store' }).catch(() => null);
  return res?.ok ? ((await res.json().catch(() => null)) as T | null) : null;
}

const TONE: Record<Tone, string> = { ok: 'bg-ok', warn: 'bg-warn', bad: 'bg-bad' };
const FROM_SERVER: Record<string, Tone> = { green: 'ok', amber: 'warn', red: 'bad', grey: 'warn' };
const count = (n: number | null | undefined): Tone => (n == null ? 'warn' : n === 0 ? 'ok' : n >= 5 ? 'bad' : 'warn');

function Dot({ tone }: { tone: Tone }) {
  return <span aria-hidden className={cn('mt-1.5 size-2.5 shrink-0 rounded-full', TONE[tone])} />;
}

/**
 * A leader's page: six plain numbers and a short list of "can I trust it" lines, each green, amber or red, with a sentence that says what to do.
 * It only reads. Where the server cannot say yet, the line says "not set up yet" and what to do, never a made-up number.
 */
export function HowAreWeDoing() {
  const { hasRole } = useAuth();
  const att = useQuery({
    queryKey: ['control', 'attention'],
    retry: false,
    queryFn: () => getJson<Attention>('/api/v1/control/attention'),
  });
  const vendors = useQuery({
    queryKey: ['late', 'vendors'],
    retry: false,
    queryFn: async () => (await fetchVendorJobs(false).catch(() => null)) as { counts?: Record<string, number> } | null,
  });
  const rfqs = useQuery({
    queryKey: ['late', 'rfqs'],
    retry: false,
    queryFn: () => getJson<{ metrics?: { overdue?: number } }>('/api/v1/rfqs?open_only=true&limit=1'),
  });
  const backups = useQuery({
    queryKey: ['control', 'backups'],
    enabled: hasRole('MANAGER'),
    retry: false,
    queryFn: () => getJson<{ summary?: { state?: string; text?: string } | null }>('/api/v1/health/backups'),
  });
  const links = useQuery({
    queryKey: ['automation', 'status'],
    retry: false,
    queryFn: () => getJson<{ links?: AutoLink[] }>('/api/v1/automation/status'),
  });

  // The server's own six numbers and trust lines (managers). When they arrive they replace the ones worked out here, so there is one source.
  const leaderNums = useQuery({
    queryKey: ['leader', 'numbers'],
    enabled: hasRole('MANAGER'),
    retry: false,
    queryFn: () =>
      getJson<{ numbers: { key: string; label: string; value: number | null; detail?: string; link?: string; tone: string }[] }>(
        '/api/v1/leader/numbers',
      ),
  });
  const leaderTrust = useQuery({
    queryKey: ['leader', 'trust'],
    enabled: hasRole('MANAGER'),
    retry: false,
    queryFn: () => getJson<{ items: { key: string; label: string; tone: string; text?: string }[] }>('/api/v1/leader/trust'),
  });
  const narrative = useQuery({
    queryKey: ['ai', 'weekly-narrative'],
    enabled: hasRole('OPERATOR'),
    retry: false,
    queryFn: () => getJson<{ text?: string; numbers_used?: unknown; as_of?: string | null; note?: string }>('/api/v1/ai/weekly-narrative'),
  });
  const nums = narrative.data?.numbers_used;
  const numbersSource = Array.isArray(nums)
    ? nums.map((n) => (typeof n === 'string' ? n : JSON.stringify(n))).join(String.fromCharCode(10))
    : nums && typeof nums === 'object'
      ? Object.entries(nums as Record<string, unknown>)
          .map(([k, v]) => `${k.replace(/_/g, ' ')}: ${String(v)}`)
          .join(String.fromCharCode(10))
      : null;
  const a = att.data;
  const c = vendors.data?.counts;
  const late = c ? (c.late ?? 0) + (c.will_miss ?? 0) : null;
  const numbers: { title: string; value: number | null | undefined; line: string; href: string; tone?: Tone }[] = [
    {
      title: 'Orders late or slipping',
      value: late,
      line: 'A vendor is late, or will make the project late.',
      href: '/contacts?section=vendors',
    },
    {
      title: 'Quotes with no answer',
      value: rfqs.data?.metrics?.overdue,
      line: 'Customers who asked for a price and have not heard back.',
      href: '/orders?tab=rfqs',
    },
    {
      title: 'Shipments with no news',
      value: a?.quiet_shipments?.count,
      line: 'No update for a week or more. Ask the forwarder.',
      href: '/logistics',
    },
    {
      title: 'Emails waiting for an OK',
      value: a?.drafts_waiting,
      line: 'Written by the app. A person decides if they go.',
      href: '/secretary/mail?filter=drafts',
    },
    {
      title: 'Engineer checks waiting',
      value: a?.gates_waiting?.count,
      line: 'Vendor drawings or photos waiting for an engineer.',
      href: '/boards?board=jobs',
    },
    ...(a?.payments_due
      ? [
          {
            title: 'Vendor payments due',
            value: a.payments_due.count,
            line: 'Payment steps that are due and not yet paid.',
            href: '/chase',
          },
        ]
      : []),
  ];

  const shownNumbers = leaderNums.data?.numbers?.length
    ? leaderNums.data.numbers.map((n) => ({
        title: n.label,
        value: n.value,
        line: n.detail ?? '',
        href: pageLink(n.link ?? '/inbox'),
        tone: FROM_SERVER[n.tone] ?? 'warn',
      }))
    : numbers;
  const find = (re: RegExp) => links.data?.links?.find((l) => re.test(`${l.key} ${l.label ?? ''}`));
  const mail = find(/mail|inbox/i);
  const monday = find(/monday/i);
  const sage = find(/sage/i);
  const bk = backups.data?.summary ?? a?.backups;
  // Read once when the page opens: what the sign-in did in this browser during the last hour.
  const [recent] = useState(() =>
    refreshLog().find((r) => /signing out|refused/i.test(String(r.did ?? '')) && Date.now() - Date.parse(String(r.at)) < 3_600_000),
  );
  const trust: { title: string; tone: Tone; line: string; todo?: string }[] = [
    bk
      ? {
          title: 'Backups',
          tone: bk.state === 'ok' ? 'ok' : bk.state === 'failed' ? 'bad' : 'warn',
          line: bk.text ?? (bk.state === 'ok' ? 'The newest backup is fine.' : 'No recent backup.'),
          todo: bk.state === 'ok' ? undefined : 'Open the System page and press Back up now.',
        }
      : { title: 'Backups', tone: 'warn', line: 'Not set up yet.', todo: 'Managers can see this once backups are running.' },
    mail
      ? {
          title: 'Mail',
          tone: mail.live ? 'ok' : 'warn',
          line: mail.live ? 'The shared mailbox is being read.' : 'The shared mailbox is not connected yet.',
          todo: mail.live ? undefined : 'Ask whoever looks after the server to add the mailbox login.',
        }
      : { title: 'Mail', tone: 'warn', line: 'Not set up yet.', todo: 'Ask whoever looks after the server.' },
    monday
      ? {
          title: 'monday',
          tone: monday.live ? 'ok' : 'warn',
          line: monday.live ? 'Boards are being read. Changes wait for a manager to send them.' : 'monday is not connected yet.',
          todo: monday.live ? undefined : 'Ask whoever looks after the server to connect it.',
        }
      : { title: 'monday', tone: 'warn', line: 'Not set up yet.', todo: 'Ask whoever looks after the server.' },
    sage
      ? {
          title: 'Sage',
          tone: 'ok',
          line: 'Files only: the app makes the files, and a person imports them into Sage.',
        }
      : { title: 'Sage', tone: 'warn', line: 'Not set up yet.', todo: 'Ask whoever looks after the server.' },
    recent
      ? {
          title: 'Sign-in',
          tone: 'bad',
          line: 'A sign-in problem happened in this browser in the last hour.',
          todo: 'Sign out and in again. If it keeps happening, tell your administrator.',
        }
      : { title: 'Sign-in', tone: 'ok', line: 'Signed in and renewing normally in this browser.' },
  ];

  const shownTrust = leaderTrust.data?.items?.length
    ? leaderTrust.data.items.map((i) => ({
        title: i.label,
        tone: FROM_SERVER[i.tone] ?? 'warn',
        line: i.text ?? '',
        todo: i.tone === 'grey' ? 'Not set up yet. Ask whoever looks after the server.' : undefined,
      }))
    : trust;
  return (
    <div className="grid gap-5">
      {narrative.data?.text && (
        <SuggestionCard title="This week in a few sentences" source={numbersSource} sourceLabel="The numbers it used">
          {narrative.data.text}
          {narrative.data.note && <span className="mt-1 block text-xs text-muted-foreground">{narrative.data.note}</span>}
        </SuggestionCard>
      )}
      <section className="grid gap-2" aria-label="Six numbers">
        <h2 className="text-xs font-medium tracking-wide text-muted-foreground uppercase">How we are doing today</h2>
        <ul className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
          {shownNumbers.map((n) => {
            const tone = n.tone ?? count(n.value);
            return (
              <li key={n.title}>
                <Link href={n.href} className="grid h-full gap-1 rounded-lg border bg-card p-4 hover:bg-muted/40">
                  <span className="flex items-center gap-2 text-xs text-muted-foreground">
                    <span aria-hidden className={cn('size-2 rounded-full', TONE[tone])} /> {n.title}
                  </span>
                  <span className="text-3xl font-semibold tabular-nums">{n.value === undefined ? '…' : (n.value ?? '–')}</span>
                  <span className="text-xs text-muted-foreground">{n.value === 0 && !n.tone ? 'All clear.' : n.line}</span>
                </Link>
              </li>
            );
          })}
        </ul>
      </section>
      <UnbilledQueue />
      <TidyUp />
      <CashPerJob />
      <section className="grid gap-2 rounded-lg border bg-card p-4" aria-label="Can I trust it">
        <h2 className="text-sm font-semibold">Can I trust it?</h2>
        <ul className="grid gap-3">
          {shownTrust.map((t) => (
            <li key={t.title} className="flex gap-3 text-[13px]">
              <Dot tone={t.tone} />
              <span className="grid gap-0.5">
                <span>
                  <span className="font-medium">{t.title}.</span> {t.line}
                </span>
                {t.todo && <span className="text-xs text-muted-foreground">What to do: {t.todo}</span>}
              </span>
            </li>
          ))}
        </ul>
        <p className="text-xs text-muted-foreground">Green is fine. Amber needs a look. Red needs someone today.</p>
      </section>
    </div>
  );
}

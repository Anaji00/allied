'use client';

import { useEffect, useState, type ReactNode } from 'react';
import Link from 'next/link';
import { useParams } from 'next/navigation';
import { useQuery } from '@tanstack/react-query';
import { ArrowLeft } from 'lucide-react';
import { EmptyState, RowsSkeleton } from '@/components/data/states';
import { Button } from '@/components/ui/button';
import { authFetch } from '@/lib/api';
import { rememberRecent } from '@/lib/recent';
import { AddQuoteContactButton } from './add-quote-contact';
import { LogNote } from './log-note';
import { dateTime, day, kindWord, money, plain, poLabel, words } from '@/lib/format';

type Person = { name?: string | null; email?: string | null; phone?: string | null; purpose?: string | null; sources?: string[] };
type Row = Record<string, string | number | null | undefined>;
type Account = {
  id: string;
  kind: 'customer' | 'vendor' | 'carrier';
  name: string;
  email?: string | null;
  phone?: string | null;
  /** Customers: the person who answers quotes (the server picks), the invoice address, and why none was found. */
  primary_contact?: { name?: string | null; email?: string | null; phone?: string | null; why?: string | null } | null;
  accounts_email?: string | null;
  shipping_email?: string | null;
  primary_contact_note?: string | null;
  last_order_at?: string | null;
  open_orders?: number;
  can_see_money?: boolean;
  people?: Person[];
  open_jobs?: Row[];
  open_quotes?: Row[];
  open_orders_list?: Row[];
  open_purchase_orders?: Row[];
  open_shipments?: Row[];
  plants?: { plant: string; equipment: number; due_soon: number; soonest_days?: number | null }[];
};
const ACCOUNTS = /^(invoices?|ap|accounts?|accounting|billing|payables?)@/i;
const PURPOSE: Record<string, string> = { invoices: 'Accounts (invoices)', invoice: 'Accounts (invoices)', billing: 'Accounts (billing)' };

type Event = {
  at: string | null;
  kind: string;
  title: string;
  sub?: string | null;
  ref?: string | null;
  link?: string | null;
  amount?: string | null;
  upcoming?: boolean;
};
type Timeline = { events: Event[]; total: number; note?: string };

const KIND = { customer: 'Customer', vendor: 'Vendor', carrier: 'Forwarder or carrier' } as const;
const EVENT_LABEL: Record<string, string> = {
  email: 'Email',
  job: 'Job',
  quote: 'Quote',
  order: 'Order',
  shipment: 'Shipment',
  note: 'Note',
  call: 'Call',
  reorder: 'Reorder',
};
const FILTERS: [string, string][] = [
  ['', 'Everything'],
  ['email', 'Email'],
  ['quote,job,order', 'Quotes, jobs, orders'],
  ['shipment', 'Shipments'],
  ['note,call', 'Notes and calls'],
];

async function getJson<T>(path: string): Promise<T | null> {
  const res = await authFetch(path, { cache: 'no-store' }).catch(() => null);
  if (!res) throw new Error('offline');
  if (!res.ok) throw new Error(res.status === 404 ? 'not-found' : `status ${res.status}`);
  return (await res.json().catch(() => null)) as T | null;
}

/** The server names a company's own page "/accounts/<id>"; the screen for it is /contacts/<id>. Every other link is used as it comes. */
const pageLink = (l: string) => {
  const m = /^\/accounts\/(.+)$/.exec(l);
  return m ? `/contacts/${encodeURIComponent(decodeURIComponent(m[1]))}` : l;
};

const str = (v: unknown) => (v == null || v === '' ? null : String(v));
const join = (...v: unknown[]) => v.map(str).filter(Boolean).join(' · ');
const dayOr = (v: unknown, pre: string) => (str(v) ? `${pre} ${day(String(v))}` : '');

function Box({ title, count, children }: { title: string; count?: number; children: ReactNode }) {
  return (
    <section className="grid gap-2 rounded-lg border bg-card p-4" aria-label={title}>
      <h2 className="text-sm font-semibold">
        {title}
        {count != null && <span className="ml-1.5 font-normal text-muted-foreground">({count})</span>}
      </h2>
      {children}
    </section>
  );
}

/** One kind of open thing, each row a link to the thing itself. Money only shows when the server sent it. Nothing shows when the list is empty. */
function Group({
  rows,
  title,
  main,
  sub,
  amount,
}: {
  rows?: Row[];
  title: string;
  main: (r: Row) => string;
  sub: (r: Row) => string;
  amount?: (r: Row) => unknown;
}) {
  if (!rows || rows.length === 0) return null;
  return (
    <div className="grid gap-1">
      <p className="text-xs font-medium text-muted-foreground">
        {title} ({rows.length})
      </p>
      <ul className="grid divide-y rounded-md border text-[13px]">
        {rows.map((r, i) => {
          const link = str(r.link);
          const value = amount?.(r);
          const body = (
            <>
              <span className="font-medium">{main(r)}</span>
              <span className="text-xs text-muted-foreground">{sub(r)}</span>
              {value != null && value !== '' && <span className="ml-auto text-xs tabular-nums">{money(value)}</span>}
            </>
          );
          return (
            <li key={i}>
              {link ? (
                <Link href={pageLink(link)} className="flex flex-wrap items-baseline gap-x-3 px-3 py-1.5 hover:bg-muted/40">
                  {body}
                </Link>
              ) : (
                <div className="flex flex-wrap items-baseline gap-x-3 px-3 py-1.5">{body}</div>
              )}
            </li>
          );
        })}
      </ul>
    </div>
  );
}

function TimelineBox({ id }: { id: string }) {
  const [kinds, setKinds] = useState('');
  const [limit, setLimit] = useState(10);
  const [maybe, setMaybe] = useState(false);
  const q = useQuery({
    queryKey: ['account', id, 'timeline', kinds, limit, maybe],
    retry: false,
    queryFn: () =>
      getJson<Timeline>(
        `/api/v1/accounts/${encodeURIComponent(id)}/timeline?limit=${limit}${kinds ? `&kinds=${kinds}` : ''}${maybe ? '&include_maybe=true' : ''}`,
      ),
  });
  if (q.error) return null;
  return (
    <Box title="What has happened">
      <div className="flex flex-wrap gap-1.5" role="group" aria-label="Show">
        {FILTERS.map(([k, label]) => (
          <Button key={k} size="xs" variant={kinds === k ? 'default' : 'outline'} onClick={() => setKinds(k)}>
            {label}
          </Button>
        ))}
      </div>
      <label className="flex items-center gap-2 text-xs text-muted-foreground">
        <input type="checkbox" checked={maybe} onChange={(e) => setMaybe(e.target.checked)} /> Also show mail that may be from this company
        (a person should confirm)
      </label>
      {q.isPending ? (
        <RowsSkeleton rows={4} />
      ) : !q.data || q.data.events.length === 0 ? (
        <p className="text-[13px] text-muted-foreground">{q.data?.note || 'Nothing has been recorded for this company yet.'}</p>
      ) : (
        <>
          <ol className="grid gap-1.5">
            {q.data.events.map((e, i) => {
              const body = (
                <>
                  <span className="w-28 shrink-0 text-xs text-muted-foreground">
                    {e.at ? dateTime(e.at) : e.upcoming ? 'Coming up' : ''}
                  </span>
                  <span className="shrink-0 rounded-full bg-muted px-2 py-0.5 text-[11px]">{EVENT_LABEL[e.kind] ?? e.kind}</span>
                  <span className="min-w-0">
                    <span className={e.upcoming ? 'font-medium text-warn' : 'font-medium'}>
                      {plain(e.title).replace(/\bPO\s+(PO[\s\-:#])/gi, '$1')}
                    </span>
                    {e.sub && <span className="block text-xs text-muted-foreground">{plain(e.sub)}</span>}
                  </span>
                  {e.amount != null && <span className="ml-auto text-xs tabular-nums">{money(e.amount)}</span>}
                </>
              );
              return (
                <li key={i} className="text-[13px]">
                  {e.link ? (
                    <Link href={pageLink(e.link)} className="flex items-baseline gap-2 rounded-md px-2 py-1 hover:bg-muted/40">
                      {body}
                    </Link>
                  ) : (
                    <div className="flex items-baseline gap-2 px-2 py-1">{body}</div>
                  )}
                </li>
              );
            })}
          </ol>
          {q.data.total > q.data.events.length && (
            <Button size="xs" variant="ghost" className="justify-self-start" onClick={() => setLimit((n) => Math.min(200, n + 20))}>
              Show more ({q.data.total - q.data.events.length} older)
            </Button>
          )}
        </>
      )}
    </Box>
  );
}

/** One company on one page: who to talk to, what is open with them, and what has happened, newest first. Read only. */
export function CompanyPage() {
  const { id: raw } = useParams<{ id: string }>();
  const id = decodeURIComponent(String(raw ?? ''));
  const q = useQuery({
    queryKey: ['account', id],
    retry: false,
    queryFn: () => getJson<Account>(`/api/v1/accounts/${encodeURIComponent(id)}`),
  });
  const openedName = q.data?.name;
  useEffect(() => {
    if (openedName) rememberRecent({ label: openedName, href: `/contacts/${encodeURIComponent(id)}`, kind: 'Company' });
  }, [openedName, id]);
  const back = (
    <Link href="/contacts" className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground">
      <ArrowLeft className="size-3.5" /> All companies
    </Link>
  );
  if (q.isPending) return <RowsSkeleton rows={6} />;
  if (q.error || !q.data) {
    const missing = (q.error as Error | null)?.message === 'not-found';
    return (
      <div className="grid gap-3">
        {back}
        <EmptyState title={missing ? 'That company isn’t here' : 'This page isn’t available yet'}>
          {missing ? 'It may have been renamed. Go back and pick it from the list.' : 'Company pages show here once they are turned on. Ask whoever looks after the app.'}
        </EmptyState>
      </div>
    );
  }
  const a = q.data;
  const plants = a.plants ?? [];
  // Quotes go to a person who answers them, not the accounts office: a named contact wins over the accounts address.
  const quoteEmail =
    a.primary_contact?.email ??
    (a.people ?? []).find((p) => p.email && !ACCOUNTS.test(p.email))?.email ??
    (a.email && !ACCOUNTS.test(a.email) ? a.email : null);
  const mailTo = quoteEmail ?? a.email;
  const accountsOnly = Boolean(a.email && ACCOUNTS.test(a.email) && !(a.people ?? []).some((p) => p.email && !ACCOUNTS.test(p.email)));
  const openCount = [a.open_jobs, a.open_quotes, a.open_orders_list, a.open_purchase_orders, a.open_shipments].reduce(
    (n, l) => n + (l?.length ?? 0),
    0,
  );
  return (
    <div className="grid min-w-0 gap-4">
      {back}
      <div className="grid gap-0.5">
        <h1 className="text-lg font-semibold">{a.name}</h1>
        <p className="text-xs text-muted-foreground">
          {join(
            KIND[a.kind] ?? a.kind,
            a.primary_contact?.name ? `${a.primary_contact.name}, ${mailTo ?? ''}` : mailTo,
            a.phone ?? a.primary_contact?.phone,
            a.last_order_at ? `last order ${day(a.last_order_at)}` : null,
            a.open_orders ? `${a.open_orders} open order${a.open_orders === 1 ? '' : 's'}` : null,
          )}
        </p>
        {(a.accounts_email || a.shipping_email) && (
          <p className="text-xs text-muted-foreground">
            {join(
              a.accounts_email ? `Invoices go to ${a.accounts_email}` : null,
              a.shipping_email ? `Shipping notices: ${a.shipping_email}` : null,
            )}
          </p>
        )}
        <div className="flex flex-wrap gap-2 pt-1.5">
          {mailTo && (
            <a
              href={`mailto:${mailTo}`}
              title={accountsOnly ? 'This is their accounts address, not a person who answers quotes.' : undefined}
              className="inline-flex min-h-9 items-center rounded-md border px-3 text-[13px] font-medium hover:bg-muted"
            >
              {accountsOnly ? 'Email their accounts office' : 'Email them'}
            </a>
          )}
          {accountsOnly && (
            <p className="flex basis-full flex-wrap items-center gap-2 text-xs text-warn">
              <span>{a.primary_contact_note || 'Only an accounts address is known. Add a person to ask for quotes.'}</span>
              {a.kind === 'customer' && (
                <AddQuoteContactButton
                  company={a.name}
                  action={{
                    label: 'Add a quote contact',
                    method: 'POST',
                    path: '/api/v1/customers/quote-contact',
                    body: { company: a.name },
                  }}
                />
              )}
            </p>
          )}
          {(a.phone ?? a.primary_contact?.phone) && (
            <a
              href={`tel:${a.phone ?? a.primary_contact?.phone}`}
              className="inline-flex min-h-9 items-center rounded-md border px-3 text-[13px] font-medium hover:bg-muted"
            >
              Call them
            </a>
          )}
          <LogNote accountId={id} name={a.name} />
          {a.kind === 'customer' && (
            <Link
              href={`/orders?tab=rfqs&new=true&customer=${encodeURIComponent(a.name)}`}
              className="inline-flex min-h-9 items-center rounded-md border px-3 text-[13px] font-medium hover:bg-muted"
            >
              Start a quote request
            </Link>
          )}
        </div>
      </div>

      {(a.people ?? []).length > 0 && (
        <Box title="People" count={a.people!.length}>
          <ul className="grid divide-y rounded-md border text-[13px]">
            {a.people!.map((p, i) => (
              <li key={i} className="flex flex-wrap items-baseline gap-x-3 px-3 py-1.5">
                <span className="font-medium">{p.name || p.email || 'Someone'}</span>
                {p.purpose && (
                  <span className="rounded-full bg-muted px-2 py-0.5 text-[11px]">{PURPOSE[p.purpose.toLowerCase()] ?? p.purpose}</span>
                )}
                {p.email && (
                  <a href={`mailto:${p.email}`} className="text-xs text-muted-foreground underline-offset-2 hover:underline">
                    {p.email}
                  </a>
                )}
                {p.phone && (
                  <a href={`tel:${p.phone}`} className="text-xs text-muted-foreground underline-offset-2 hover:underline">
                    {p.phone}
                  </a>
                )}
                {p.sources?.length ? <span className="ml-auto text-xs text-muted-foreground">from {p.sources.join(', ')}</span> : null}
              </li>
            ))}
          </ul>
        </Box>
      )}

      {plants.length > 0 && (
        <Box title="Plants and parts" count={plants.length}>
          <ul className="grid divide-y rounded-md border text-[13px]">
            {plants.map((p) => (
              <li key={p.plant}>
                <Link
                  href={`/jobs?q=${encodeURIComponent(p.plant)}`}
                  className="flex flex-wrap items-baseline gap-x-3 px-3 py-1.5 hover:bg-muted/40"
                >
                  <span className="font-medium underline-offset-2 hover:underline">{p.plant}</span>
                  <span className="text-xs text-muted-foreground">
                    {p.equipment} {p.equipment === 1 ? 'machine' : 'machines'}
                  </span>
                  <span className={p.due_soon > 0 ? 'text-xs font-medium text-warn' : 'text-xs text-muted-foreground'}>
                    {p.due_soon > 0
                      ? p.soonest_days != null && p.soonest_days < 0
                        ? `${p.due_soon} part${p.due_soon === 1 ? ' is' : 's are'} due, the first ${-p.soonest_days} ${p.soonest_days === -1 ? 'day' : 'days'} overdue`
                        : `${p.due_soon} part${p.due_soon === 1 ? '' : 's'} due soon${p.soonest_days != null ? `, the first in ${p.soonest_days} days` : ''}`
                      : 'Nothing due soon'}
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        </Box>
      )}

      {openCount > 0 && (
        <Box title="Open work" count={openCount}>
          <Group
            title="Open jobs"
            rows={a.open_jobs}
            main={(r) => String(r.title || r.ref)}
            sub={(r) =>
              join(
                r.ref,
                r.sales_order_number ? `SO ${r.sales_order_number}` : null,
                r.po_number ? `PO ${r.po_number}` : null,
                r.status ? words(String(r.status)) : null,
                dayOr(r.promised_on, 'promised'),
                dayOr(r.eta_on, 'arrives'),
              )
            }
            amount={(r) => r.amount}
          />
          <Group
            title="Open quotes"
            rows={a.open_quotes}
            main={(r) => String(r.subject || r.number)}
            sub={(r) =>
              join(
                r.number,
                r.status ? words(String(r.status)) : null,
                r.quote_number ? `quote ${r.quote_number}` : null,
                r.owner ? `with ${r.owner}` : null,
              )
            }
            amount={(r) => r.amount}
          />
          <Group
            title="Open orders"
            rows={a.open_orders_list}
            main={(r) => `Order ${r.sales_order_number}`}
            sub={(r) => join(r.customer_po_number ? `their ${poLabel(String(r.customer_po_number))}` : null, r.status ? kindWord(String(r.status)) : null)}
            amount={(r) => r.amount}
          />
          <Group
            title="Open purchase orders"
            rows={a.open_purchase_orders}
            main={(r) => `PO ${r.po_number}`}
            sub={(r) => join(r.job_ref, r.status ? words(String(r.status)) : null, dayOr(r.sent_at, 'sent'))}
            amount={(r) => r.total}
          />
          <Group
            title="Open shipments"
            rows={a.open_shipments}
            main={(r) => String(r.reference || `Shipment ${r.id}`)}
            sub={(r) => join(r.container_no, r.status ? words(String(r.status)) : null, r.forwarder, dayOr(r.eta, 'arrives'))}
          />
        </Box>
      )}
      <TimelineBox id={id} />
    </div>
  );
}

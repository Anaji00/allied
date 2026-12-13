'use client';

import { useEffect, useState } from 'react';
import Link from 'next/link';
import { AddQuoteContactButton, type AddQuoteContact } from './add-quote-contact';
import { useRouter } from 'next/navigation';
import { RowActions, useServerRowActions, withNext, type ServerAction, type NextAction } from '@/components/data/row-actions';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { EmptyState, ErrorState, RowsSkeleton } from '@/components/data/states';
import { Input } from '@/components/ui/input';
import { authFetch } from '@/lib/api';
import { date } from '@/lib/format';
import { ask } from '@/lib/ask';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { useAuth } from '@/context/AuthContext';

type Contact = {
  editable?: boolean;
  locked_reason?: string | null;
  actions?: ServerAction[];
  next_action?: NextAction | null;
  ref: string;
  add_quote_contact?: AddQuoteContact | null;
  /** The id of the company page (kind:ref); null when the row has nothing to build it from. */
  account_id?: string | null;
  name: string;
  email?: string | null;
  phone?: string | null;
  contact?: string | null;
  accounts_contact?: string | null;
  last_order_at?: string | null;
  open_orders?: number;
  owner?: string | null;
  /** What this address is for (for example "Quotes"), and a note on who to send quotes to. */
  email_purpose?: string | null;
  quote_contact_note?: string | null;
  source?: string | null;
  add_to_contacts?: { label: string; method: string; path: string; body?: Record<string, unknown> } | null;
};

/** The customers (or any kind of contact) as one simple list with search: who they are, who looks after them, what is open. */
export function ContactsList({ kind }: { kind: 'customer' | 'vendor' | 'carrier' }) {
  const [draft, setDraft] = useState('');
  const [q, setQ] = useState('');
  useEffect(() => {
    const t = setTimeout(() => setQ(draft.trim()), 200);
    return () => clearTimeout(t);
  }, [draft]);
  const client = useQueryClient();
  const router = useRouter();
  const serverActions = useServerRowActions(() => void client.invalidateQueries({ queryKey: ['contacts'] }));
  const [limit, setLimit] = useState(100);
  const { hasRole } = useAuth();
  const promote = async (c: Contact) => {
    const a = c.add_to_contacts;
    if (!a) return;
    const post = async (extra: Record<string, unknown>) => {
      const res = await authFetch(a.path, {
        method: a.method,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...(a.body ?? {}), ...extra }),
      });
      const out = (await res.json().catch(() => null)) as { detail?: unknown; version?: string; message?: string } | null;
      if (!res.ok) throw new Error(typeof out?.detail === 'string' ? out.detail : `That didn’t save (${res.status}).`);
      return out ?? {};
    };
    try {
      const pre = await post({});
      if (!(await ask(`Add ${c.name} to Contacts? ${pre.message ?? 'Nothing is sent.'}`, { yes: 'Yes, add them' }))) return;
      await post({ confirm: true, version: pre.version });
      toast.success(`${c.name} is in Contacts`);
      void client.invalidateQueries({ queryKey: ['contacts'] });
    } catch (e) {
      toast.error('Not added', { description: (e as Error).message });
    }
  };
  const list = useQuery({
    enabled: hasRole('OPERATOR'),
    queryKey: ['contacts', kind, q, limit],
    queryFn: async (): Promise<{ items: Contact[]; total: number } | null> => {
      const res = await authFetch(
        `/api/v1/contacts?kind=${kind}&q=${encodeURIComponent(q)}&limit=${limit}&sort=name${kind === 'customer' ? '&include_requests=true' : ''}`,
        {
          cache: 'no-store',
        },
      ).catch(() => null);
      // A refused role is not "not switched on": say so.
      if (res?.status === 403) throw new Error('403');
      return res?.ok ? ((await res.json()) as { items: Contact[]; total: number }) : null;
    },
    placeholderData: (prev) => prev,
    retry: false,
  });
  // Company pages exist for companies on the master list. A name links only when the server gave it an id.
  const accounts = useQuery({
    enabled: hasRole('OPERATOR'),
    queryKey: ['accounts', kind],
    retry: false,
    staleTime: 60_000,
    queryFn: async (): Promise<Record<string, string>> => {
      const res = await authFetch(`/api/v1/accounts?kind=${kind}&limit=1000`, { cache: 'no-store' }).catch(() => null);
      if (!res?.ok) return {};
      const body = (await res.json().catch(() => null)) as { items?: { id: string; name: string }[] } | null;
      return Object.fromEntries((body?.items ?? []).map((a) => [a.name.trim().toLowerCase(), a.id]));
    },
  });
  const rows = list.data?.items ?? [];
  // The server's total includes the request-only rows; never claim fewer than the rows shown.
  const shownTotal = Math.max(list.data?.total ?? 0, rows.length);
  // A column that says the same thing on every row tells the reader nothing, so it is left out.
  const showOwner = new Set(rows.map((c) => c.owner || '')).size > 1;
  const showOpen = rows.some((c) => (c.open_orders ?? 0) > 0);
  const showLast = rows.some((c) => c.last_order_at);
  return (
    <div className="grid gap-3">
      <Input
        type="search"
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        placeholder={`Search ${kind}s`}
        aria-label={`Search ${kind}s`}
        className="max-w-xs"
      />
      {!hasRole('OPERATOR') ? (
        <EmptyState title="You don’t have permission to see this">
          Contacts are for staff who work on orders. Ask a manager if you need them.
        </EmptyState>
      ) : list.isError ? (
        <ErrorState error={list.error} onRetry={() => void list.refetch()} />
      ) : list.isPending && !list.data ? (
        <RowsSkeleton rows={6} />
      ) : !list.data ? (
        <EmptyState title="Not ready yet">The list of {kind}s shows here once it is turned on. Ask whoever looks after the app.</EmptyState>
      ) : rows.length === 0 ? (
        <EmptyState
          title={`No ${kind}s found`}
          action={
            draft ? (
              <button
                type="button"
                className="rounded-md border px-3 py-1.5 text-sm font-medium hover:bg-muted"
                onClick={() => {
                  setDraft('');
                  setQ('');
                }}
              >
                Clear the search
              </button>
            ) : undefined
          }
        >
          Try a shorter search.
        </EmptyState>
      ) : (
        <div className="overflow-x-auto rounded-lg border bg-card">
          <table className="w-full border-collapse text-[13px]">
            <thead className="text-left text-xs text-muted-foreground">
              <tr>
                <th className="px-3 py-2 font-medium">Name</th>
                <th className="px-3 py-2 font-medium">Contact</th>
                {showOwner && <th className="px-3 py-2 font-medium max-md:hidden">Looked after by</th>}
                {showOpen && <th className="px-3 py-2 text-right font-medium">Open orders</th>}
                {showLast && <th className="px-3 py-2 font-medium max-md:hidden">Last order</th>}
                <th className="px-3 py-2">
                  <span className="sr-only">Next step</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {rows.map((c) => (
                <tr key={c.ref} className="border-t">
                  <td className="px-3 py-2 font-medium">
                    {(c.account_id ?? accounts.data?.[c.name.trim().toLowerCase()]) ? (
                      <Link
                        href={`/contacts/${encodeURIComponent((c.account_id ?? accounts.data?.[c.name.trim().toLowerCase()]) as string)}`}
                        className="underline-offset-2 hover:underline"
                      >
                        {c.name}
                      </Link>
                    ) : (
                      c.name
                    )}
                  </td>
                  <td className="px-3 py-2 text-muted-foreground">
                    {c.source && c.source !== 'account' && (
                      <span className="mb-0.5 block text-xs text-foreground">
                        Only on {c.source === 'job' ? 'a job' : 'a quote request'}, not in Contacts yet.{' '}
                        {c.add_to_contacts && hasRole('MANAGER') && (
                          <Button size="xs" variant="outline" onClick={() => void promote(c)}>
                            {c.add_to_contacts.label || 'Add to Contacts'}
                          </Button>
                        )}
                      </span>
                    )}
                    {[c.contact, c.email, c.phone].filter(Boolean).join(' · ') || '–'}
                    {c.accounts_contact && c.accounts_contact !== c.contact && (
                      <span className="block text-xs">Accounts: {c.accounts_contact}</span>
                    )}
                    {c.email_purpose && <span className="block text-xs">{c.email_purpose}</span>}
                    {c.quote_contact_note && (
                      <span className="block text-xs text-foreground">
                        Nobody to send quotes to yet.{' '}
                        {c.add_quote_contact ? <AddQuoteContactButton action={c.add_quote_contact} company={c.name} /> : null}
                      </span>
                    )}
                  </td>
                  {showOwner && <td className="px-3 py-2 max-md:hidden">{c.owner || '–'}</td>}
                  {showOpen && <td className="px-3 py-2 text-right tabular-nums">{c.open_orders ?? 0}</td>}
                  {showLast && <td className="px-3 py-2 max-md:hidden">{c.last_order_at ? date(c.last_order_at) : '–'}</td>}
                  <td className="px-3 py-2">
                    {/* A name that exists only on a request or a job has no company page yet, so no row buttons. */}
                    {!(c.source && c.source !== 'account') && (
                      <RowActions
                        rowLabel={c.name}
                        main={serverActions(withNext(c), c.ref)[0] ?? null}
                        more={[...serverActions(withNext(c), c.ref).slice(1)]}
                      />
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {list.data && (
        <div className="flex flex-wrap items-center gap-3 text-xs text-muted-foreground">
          <span>
            Showing {rows.length} of {shownTotal}.
          </span>
          {shownTotal > rows.length && (
            <button
              type="button"
              className="font-medium text-foreground underline underline-offset-2"
              onClick={() => setLimit((n) => n + 100)}
            >
              Show more ({Math.max(0, shownTotal - rows.length)} remaining)
            </button>
          )}
        </div>
      )}
    </div>
  );
}

'use client';

import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import { Download, Loader2, Printer } from 'lucide-react';
import { DataTable, columnHelper } from '@/components/data/data-table';
import { DownloadMenu } from '@/components/data/download-menu';
import { FilterChips } from '@/components/data/filters';
import { EmptyState, RowsSkeleton } from '@/components/data/states';
import { ToneBadge, type Tone } from '@/components/data/tone-badge';
import { Button } from '@/components/ui/button';
import { useAuth } from '@/context/AuthContext';
import { authFetch } from '@/lib/api';
import { openDocument } from '@/lib/assistant-api';
import { poLabel, since } from '@/lib/format';
import { useOrders } from './use-orders';

type State = 'QUEUED' | 'READY' | 'FAILED' | 'PRINTED';
type Job = {
  sales_order_number: string;
  customer_po_number?: string | null;
  status: State;
  attempts: number;
  last_error?: string | null;
  ready?: boolean;
  created_at?: string | null;
  ready_at?: string | null;
  printed_at?: string | null;
  printed_by?: string | null;
  download?: string | null;
};
type Queue = { counts: Partial<Record<State, number>>; jobs: Job[] };

const LABEL: Record<State, { label: string; tone: Tone }> = {
  QUEUED: { label: 'Being made', tone: 'neutral' },
  READY: { label: 'Ready to print', tone: 'ok' },
  FAILED: { label: 'Needs a person', tone: 'bad' },
  PRINTED: { label: 'Printed', tone: 'neutral' },
};
const FILTERS = ['READY', 'QUEUED', 'FAILED', 'PRINTED'] as const;

async function problem(res: Response) {
  const detail = await res
    .json()
    .then((j) => j?.detail)
    .catch(() => null);
  return typeof detail === 'string' ? detail : `That didn’t work (${res.status}).`;
}

/** One shared query, so the tab can show the "needs a person" count too. */
export function usePackingQueue(state?: State) {
  return useQuery({
    queryKey: ['packing-slips', state ?? 'all'],
    queryFn: async (): Promise<Queue | null> => {
      const res = await authFetch(`/api/v1/packing-slips/queue${state ? `?state=${state}` : ''}`, { cache: 'no-store' });
      // Until the database update is applied the route returns 404; show "not available yet" rather than an error.
      if (res.status === 404) return null;
      if (!res.ok) throw new Error(await problem(res));
      return (await res.json()) as Queue;
    },
    refetchInterval: 30_000,
    retry: false,
  });
}

const col = columnHelper<Job>();

export function PackingSlips() {
  const { hasRole } = useAuth();
  const client = useQueryClient();
  const [picked, setPicked] = useState<State | null>(null);
  const summary = usePackingQueue();
  const allCounts = summary.data?.counts ?? {};
  const state: State = picked ?? ((allCounts.FAILED ?? 0) > 0 ? 'FAILED' : 'READY');
  const queue = usePackingQueue(state);
  const counts = summary.data?.counts ?? queue.data?.counts ?? {};
  const orders = useOrders({ q: '', view: 'all', vendor: '', page: 1 });
  const printableOrders = (orders.data?.items ?? []).filter((o) => o.has_packing_slip);

  const act = useMutation({
    mutationFn: async ({ so, what }: { so: string; what: 'retry' | 'printed' }) => {
      const res = await authFetch(`/api/v1/packing-slips/${encodeURIComponent(so)}/${what}`, { method: 'POST' });
      if (!res.ok) throw new Error(await problem(res));
    },
    onSuccess: (_r, v) => {
      toast.success(v.what === 'retry' ? 'Trying again' : 'Marked as printed');
      void client.invalidateQueries({ queryKey: ['packing-slips'] });
    },
    onError: (e) => toast.error('That didn’t go through', { description: e.message }),
  });
  const open = useMutation({
    mutationFn: (href: string) => openDocument(href),
    onError: (e) => toast.error('Couldn’t open the packing slip', { description: e.message }),
  });

  const columns = col.columns([
    col.accessor('customer_po_number', {
      header: 'Customer PO',
      cell: (c) => (
        <span className="grid">
          <span className="font-mono text-xs">{c.getValue() || '–'}</span>
          <span className="text-xs text-muted-foreground">Our order {c.row.original.sales_order_number}</span>
        </span>
      ),
    }),
    col.accessor('status', {
      header: 'State',
      cell: (c) => {
        const s = LABEL[c.getValue()];
        const j = c.row.original;
        return (
          <span className="grid gap-0.5">
            <ToneBadge tone={s.tone}>{s.label}</ToneBadge>
            {j.status === 'FAILED' && j.last_error && (
              <span className="line-clamp-2 max-w-72 text-xs text-bad" title={j.last_error}>
                {j.last_error}
              </span>
            )}
            {j.status === 'QUEUED' && j.attempts > 0 && (
              <span className="text-xs text-muted-foreground">Try {j.attempts}, will try again</span>
            )}
          </span>
        );
      },
    }),
    col.accessor('created_at', {
      header: 'Queued',
      cell: (c) => (c.getValue() ? since(c.getValue()!) : '–'),
    }),
    col.display({
      id: 'actions',
      header: '',
      meta: { align: 'right' },
      cell: ({ row }) => {
        const j = row.original;
        return (
          <span className="flex justify-end gap-1.5" onClick={(e) => e.stopPropagation()}>
            {j.download && (j.status === 'READY' || j.status === 'PRINTED') && (
              <Button size="sm" variant="outline" disabled={open.isPending} onClick={() => open.mutate(j.download!)}>
                <Download /> Open
              </Button>
            )}
            {hasRole('OPERATOR') && j.status === 'READY' && (
              <Button size="sm" disabled={act.isPending} onClick={() => act.mutate({ so: j.sales_order_number, what: 'printed' })}>
                Mark printed
              </Button>
            )}
            {hasRole('OPERATOR') && j.status === 'FAILED' && (
              <Button size="sm" disabled={act.isPending} onClick={() => act.mutate({ so: j.sales_order_number, what: 'retry' })}>
                {act.isPending && <Loader2 className="animate-spin" />} Try again
              </Button>
            )}
          </span>
        );
      },
    }),
  ]);

  if (queue.isPending) return <RowsSkeleton />;
  if (queue.isError) return <EmptyState title="Couldn’t load packing slips">{queue.error.message}</EmptyState>;
  if (queue.data === null)
    return (
      <EmptyState title="Not ready yet">
        Packing slips will be made and queued here for each new order once it is turned on. Ask whoever looks after the app.
      </EmptyState>
    );

  return (
    <div className="grid gap-4">
      <p className="text-sm text-muted-foreground">
        A packing slip is made when the order is ready to ship. If there is none yet, the Packing slip column on the Orders list says why.
        If one can’t be made, it tries again, then asks for a person.
      </p>
      <div className="flex flex-wrap items-center gap-2">
        <FilterChips
          label="Show"
          value={state}
          onChange={setPicked}
          options={FILTERS.map((f) => ({
            value: f,
            label: LABEL[f].label,
            count: counts[f],
            tone: f === 'FAILED' ? ('bad' as const) : undefined,
          }))}
        />
        {hasRole('OPERATOR') && <DownloadMenu list="packing-slips" className="ml-auto" />}
      </div>
      <DataTable
        label="Packing slips"
        columns={columns}
        data={queue.data.jobs}
        getRowId={(j) => j.sales_order_number}
        minWidth={640}
        empty={
          state === 'READY' && printableOrders.length > 0 ? (
            <div className="grid gap-2 rounded-lg border bg-card p-4">
              <p className="text-sm font-medium">
                {printableOrders.length} order{printableOrders.length === 1 ? '' : 's'} ready to print
              </p>
              <ul className="grid divide-y rounded-md border text-[13px]">
                {printableOrders.map((o) => (
                  <li key={o.sales_order_number} className="flex flex-wrap items-center gap-3 px-3 py-2">
                    <span className="font-mono text-xs font-medium">{o.sales_order_number}</span>
                    {o.customer_po_number && (
                      <span className="font-mono text-xs text-muted-foreground">{poLabel(o.customer_po_number)}</span>
                    )}
                    <span className="min-w-0 flex-1 truncate">{o.customer_name}</span>
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={open.isPending}
                      onClick={() => open.mutate(`/api/v1/orders/${encodeURIComponent(o.sales_order_number)}/packing-slip`)}
                    >
                      <Printer /> Print
                    </Button>
                  </li>
                ))}
              </ul>
            </div>
          ) : (
            <EmptyState title="No packing slips here">
              No packing slip is in this queue right now. Once one is made it shows up here, ready to print.
            </EmptyState>
          )
        }
      />
    </div>
  );
}

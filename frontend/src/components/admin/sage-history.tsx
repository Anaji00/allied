'use client';

import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import { Loader2 } from 'lucide-react';
import { Field } from '@/components/data/filters';
import { ToneBadge } from '@/components/data/tone-badge';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Textarea } from '@/components/ui/textarea';
import { useAuth } from '@/context/AuthContext';
import { authFetch } from '@/lib/api';
import { dateTime } from '@/lib/format';

type Batch = {
  id: number;
  kind: 'sales_orders' | 'purchase_orders';
  created_by?: string | null;
  created_at?: string | null;
  file_name: string;
  order_ids: string[];
  order_count: number;
  status: 'downloaded' | 'imported' | 'put_back';
  imported_by?: string | null;
  imported_at?: string | null;
  put_back_by?: string | null;
  put_back_at?: string | null;
  put_back_reason?: string | null;
};

const WHAT = { sales_orders: 'Sales orders', purchase_orders: 'Supplier POs' } as const;
const STATE = {
  downloaded: { label: 'Downloaded, not yet imported', tone: 'warn' },
  imported: { label: 'Imported into Sage', tone: 'ok' },
  put_back: { label: 'Put back', tone: 'neutral' },
} as const;
const who = (e?: string | null) => (e ? e.split('@')[0].replace(/[._]/g, ' ') : '');

async function post(path: string, body?: unknown) {
  const res = await authFetch(path, {
    method: 'POST',
    headers: body ? { 'Content-Type': 'application/json' } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!res.ok) {
    const j = (await res.json().catch(() => null)) as { detail?: unknown } | null;
    throw new Error(typeof j?.detail === 'string' ? j.detail : `That didn’t work (${res.status}).`);
  }
}

/**
 * Every file taken for Sage: who took it, when, how many orders, and where it stands. A file is marked once it has been imported; a manager can put a
 * whole file back so its orders go into the next one (a reason is needed once it was imported). Hidden until the server keeps this history.
 */
export function SageHistory() {
  const { hasRole } = useAuth();
  const client = useQueryClient();
  const [putting, setPutting] = useState<Batch | null>(null);
  const [reason, setReason] = useState('');
  const q = useQuery({
    queryKey: ['sage', 'batches'],
    enabled: hasRole('OPERATOR'),
    retry: false,
    queryFn: async () => {
      const res = await authFetch('/api/v1/sage/export/batches?limit=30', { cache: 'no-store' }).catch(() => null);
      return res?.ok ? ((await res.json().catch(() => null)) as Batch[] | null) : null;
    },
  });
  const refresh = () => {
    void client.invalidateQueries({ queryKey: ['sage'] });
    void client.invalidateQueries({ queryKey: ['orders'] });
  };
  const imported = useMutation({
    mutationFn: (b: Batch) => post(`/api/v1/sage/export/batches/${b.id}/imported`),
    onSuccess: () => {
      toast.success('Marked as imported into Sage');
      window.dispatchEvent(new Event('allied:sage-imported'));
      refresh();
    },
    onError: (e) => toast.error('Not marked', { description: e.message }),
  });
  const back = useMutation({
    mutationFn: (b: Batch) => post(`/api/v1/sage/export/batches/${b.id}/put-back`, { reason: reason.trim() }),
    onSuccess: (_d, b) => {
      toast.success(`${b.order_count} order${b.order_count === 1 ? '' : 's'} will be in the next file`);
      setPutting(null);
      setReason('');
      refresh();
    },
    onError: (e) => toast.error('Not put back', { description: e.message }),
  });
  if (!hasRole('OPERATOR') || !q.data) return null;
  const rows = q.data;
  return (
    <section className="grid gap-2 rounded-lg border bg-card p-4" aria-label="Files taken for Sage">
      <div>
        <h2 className="text-sm font-semibold">Files taken for Sage</h2>
        <p className="text-xs text-muted-foreground">
          Step 2: after Sage has loaded a file, press “Mark as imported”. If a file never arrived, a manager can put it back so its orders
          go in the next one.
        </p>
      </div>
      {rows.length === 0 ? (
        <p className="text-[13px] text-muted-foreground">No file has been taken yet.</p>
      ) : (
        <ul className="grid divide-y rounded-md border text-[13px]">
          {rows.map((b) => {
            const st = STATE[b.status] ?? STATE.downloaded;
            return (
              <li key={b.id} className="grid gap-1 px-3 py-2">
                <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                  <span className="font-medium">{WHAT[b.kind] ?? b.kind}</span>
                  <span className="text-xs text-muted-foreground">
                    {b.order_count} {b.order_count === 1 ? 'order' : 'orders'} · taken by {who(b.created_by) || 'someone'}{' '}
                    {b.created_at ? dateTime(b.created_at) : ''}
                  </span>
                  <ToneBadge tone={st.tone}>{st.label}</ToneBadge>
                  <span className="ml-auto flex flex-wrap items-center gap-2">
                    {b.status === 'downloaded' && (
                      <Button size="xs" disabled={imported.isPending} onClick={() => imported.mutate(b)}>
                        {imported.isPending && imported.variables?.id === b.id && <Loader2 className="animate-spin" />} Mark as imported
                      </Button>
                    )}
                    {b.status !== 'put_back' && hasRole('MANAGER') && (
                      <Button
                        size="xs"
                        variant="outline"
                        onClick={() => {
                          setPutting(b);
                          setReason('');
                        }}
                      >
                        {b.status === 'imported' ? 'Put back (a manager, with a reason)' : 'Put back'}
                      </Button>
                    )}
                  </span>
                </div>
                {b.status === 'imported' && b.imported_at && (
                  <p className="text-xs text-muted-foreground">
                    Imported by {who(b.imported_by) || 'someone'} {dateTime(b.imported_at)}.
                  </p>
                )}
                {b.status === 'put_back' && (
                  <p className="text-xs text-muted-foreground">
                    Put back by {who(b.put_back_by) || 'a manager'} {b.put_back_at ? dateTime(b.put_back_at) : ''}
                    {b.put_back_reason ? `: ${b.put_back_reason}` : ''}. Its orders are in the next file.
                  </p>
                )}
                <details className="text-xs text-muted-foreground">
                  <summary className="cursor-pointer">Which orders</summary>
                  <p className="mt-1 font-mono break-words">{b.order_ids.join(', ') || 'None listed'}</p>
                </details>
              </li>
            );
          })}
        </ul>
      )}
      {putting && (
        <Dialog open onOpenChange={(o) => !o && !back.isPending && setPutting(null)}>
          <DialogContent className="sm:max-w-md">
            <DialogHeader>
              <DialogTitle>Put this file back?</DialogTitle>
              <DialogDescription>
                {putting.order_count} {putting.order_count === 1 ? 'order' : 'orders'} will go into the next{' '}
                {WHAT[putting.kind].toLowerCase()} file.
                {putting.status === 'imported'
                  ? ' This file was already imported into Sage, so putting it back can make the same orders appear twice there. Write why.'
                  : ' Do this when the file never reached Sage.'}
              </DialogDescription>
            </DialogHeader>
            <Field label={putting.status === 'imported' ? 'Why (required)' : 'Why (optional)'}>
              <Textarea rows={3} value={reason} onChange={(e) => setReason(e.target.value)} />
            </Field>
            <DialogFooter>
              <Button variant="ghost" disabled={back.isPending} onClick={() => setPutting(null)}>
                No, keep it
              </Button>
              <Button
                disabled={back.isPending || (putting.status === 'imported' && reason.trim().length < 4)}
                onClick={() => back.mutate(putting)}
              >
                {back.isPending && <Loader2 className="animate-spin" />} Yes, put it back
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      )}
    </section>
  );
}

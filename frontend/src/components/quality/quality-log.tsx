'use client';

import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import { Loader2, Plus } from 'lucide-react';
import { Field, NativeSelect } from '@/components/data/filters';
import { ToneBadge } from '@/components/data/tone-badge';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { useAuth } from '@/context/AuthContext';
import { authFetch } from '@/lib/api';
import { day, money } from '@/lib/format';

type Event = {
  id: number;
  kind: string;
  order_ref?: string | null;
  vendor?: string | null;
  customer?: string | null;
  description: string;
  amount?: string | null;
  status: string;
  outcome?: string | null;
  created_by?: string | null;
  created_at?: string | null;
  closed_at?: string | null;
};
type Out = { total: number; open: number; items: Event[] };

const KINDS: [string, string][] = [
  ['defect', 'A defect'],
  ['remake', 'A remake'],
  ['credit', 'A credit'],
];

async function call<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
  const res = await authFetch(`/api/v1/quality-events${path}`, {
    method,
    headers: body ? { 'Content-Type': 'application/json' } : undefined,
    body: body ? JSON.stringify(body) : undefined,
    cache: 'no-store',
  });
  const out = (await res.json().catch(() => null)) as (T & { detail?: unknown }) | null;
  if (!res.ok) throw new Error(typeof out?.detail === 'string' ? out.detail : `That didn’t work (${res.status}).`);
  return out as T;
}

const BLANK = { kind: 'defect', description: '', order_ref: '', vendor: '', customer: '', amount: '' };

/** Problems with the work, written as fields instead of notes: what kind, which order and vendor, what it cost, and how it ended. */
export function QualityLog() {
  const { hasRole } = useAuth();
  const client = useQueryClient();
  const [onlyOpen, setOnlyOpen] = useState(true);
  const [adding, setAdding] = useState(false);
  const [closing, setClosing] = useState<Event | null>(null);
  const [outcome, setOutcome] = useState('');
  const [f, setF] = useState(BLANK);
  const q = useQuery({
    queryKey: ['quality-events', onlyOpen],
    enabled: hasRole('OPERATOR'),
    retry: false,
    queryFn: () => call<Out>(onlyOpen ? '?status=OPEN' : ''),
  });
  const refresh = () => void client.invalidateQueries({ queryKey: ['quality-events'] });
  const add = useMutation({
    mutationFn: () =>
      call('', 'POST', {
        kind: f.kind,
        description: f.description.trim(),
        ...(f.order_ref.trim() ? { order_ref: f.order_ref.trim() } : {}),
        ...(f.vendor.trim() ? { vendor: f.vendor.trim() } : {}),
        ...(f.customer.trim() ? { customer: f.customer.trim() } : {}),
        ...(hasRole('MANAGER') && f.amount.trim() ? { amount: f.amount.trim() } : {}),
      }),
    onSuccess: () => {
      toast.success('Logged');
      setAdding(false);
      setF(BLANK);
      refresh();
    },
    onError: (e) => toast.error('That didn’t save', { description: e.message }),
  });
  const close = useMutation({
    mutationFn: () => call(`/${closing?.id}/close`, 'POST', { outcome: outcome.trim() }),
    onSuccess: () => {
      toast.success('Closed');
      setClosing(null);
      setOutcome('');
      refresh();
    },
    onError: (e) => toast.error('That didn’t save', { description: e.message }),
  });
  if (!hasRole('OPERATOR') || !q.data) return null;
  const items = q.data.items ?? [];
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });
  return (
    <section className="grid gap-2 rounded-lg border bg-card p-4" aria-label="Defects, remakes and credits">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="text-sm font-semibold">Defects, remakes and credits</h2>
        <span className="text-xs text-muted-foreground">{q.data.open} open</span>
        <label className="ml-auto flex items-center gap-1.5 text-xs">
          <input type="checkbox" className="size-4" checked={!onlyOpen} onChange={(e) => setOnlyOpen(!e.target.checked)} /> Show closed too
        </label>
        <Button size="xs" variant="outline" onClick={() => setAdding(true)}>
          <Plus /> Log a problem
        </Button>
      </div>
      {items.length === 0 ? (
        <p className="text-[13px] text-muted-foreground">Nothing logged. When a part comes back wrong, log it here instead of in a note.</p>
      ) : (
        <ul className="grid divide-y rounded-md border text-[13px]">
          {items.map((e) => (
            <li key={e.id} className="grid gap-0.5 px-3 py-2">
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                <ToneBadge tone={e.status === 'OPEN' ? 'warn' : 'ok'}>{KINDS.find(([k]) => k === e.kind)?.[1] ?? e.kind}</ToneBadge>
                {e.order_ref && <span className="text-xs">Order {e.order_ref}</span>}
                {e.vendor && <span className="text-xs text-muted-foreground">{e.vendor}</span>}
                {e.customer && <span className="text-xs text-muted-foreground">{e.customer}</span>}
                {e.amount != null && <span className="text-xs tabular-nums">{money(e.amount)}</span>}
                <span className="ml-auto text-xs text-muted-foreground">
                  {e.status === 'OPEN'
                    ? e.created_at
                      ? `since ${day(e.created_at)}`
                      : ''
                    : e.closed_at
                      ? `closed ${day(e.closed_at)}`
                      : 'closed'}
                </span>
                {e.status === 'OPEN' && (
                  <Button size="xs" variant="outline" onClick={() => setClosing(e)}>
                    Close
                  </Button>
                )}
              </div>
              <p>{e.description}</p>
              {e.outcome && <p className="text-xs text-muted-foreground">How it ended: {e.outcome}</p>}
            </li>
          ))}
        </ul>
      )}
      {adding && (
        <Dialog open onOpenChange={(o) => !o && setAdding(false)}>
          <DialogContent className="sm:max-w-md">
            <DialogHeader>
              <DialogTitle>Log a problem</DialogTitle>
              <DialogDescription>
                What went wrong, on which order, with which vendor. It stays open until someone closes it with how it ended.
              </DialogDescription>
            </DialogHeader>
            <Field label="What kind">
              <NativeSelect value={f.kind} onChange={set('kind')}>
                {KINDS.map(([k, l]) => (
                  <option key={k} value={k}>
                    {l}
                  </option>
                ))}
              </NativeSelect>
            </Field>
            <Field label="What happened (required)">
              <Input value={f.description} onChange={set('description')} />
            </Field>
            <div className="grid gap-3 sm:grid-cols-2">
              <Field label="Order (optional)">
                <Input value={f.order_ref} onChange={set('order_ref')} />
              </Field>
              <Field label="Vendor (optional)">
                <Input value={f.vendor} onChange={set('vendor')} />
              </Field>
              <Field label="Customer (optional)">
                <Input value={f.customer} onChange={set('customer')} />
              </Field>
              {hasRole('MANAGER') && (
                <Field label="Cost, in dollars (optional)">
                  <Input
                    inputMode="decimal"
                    value={f.amount}
                    onChange={(e) => setF({ ...f, amount: e.target.value.replace(/[^\d.]/g, '') })}
                  />
                </Field>
              )}
            </div>
            <DialogFooter>
              <Button variant="ghost" onClick={() => setAdding(false)}>
                Cancel
              </Button>
              <Button disabled={!f.description.trim() || add.isPending} onClick={() => add.mutate()}>
                {add.isPending && <Loader2 className="animate-spin" />} Log it
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      )}
      {closing && (
        <Dialog open onOpenChange={(o) => !o && setClosing(null)}>
          <DialogContent className="sm:max-w-md">
            <DialogHeader>
              <DialogTitle>Close this problem</DialogTitle>
              <DialogDescription>{closing.description}</DialogDescription>
            </DialogHeader>
            <Field label="How did it end? (required)">
              <Input value={outcome} onChange={(e) => setOutcome(e.target.value)} placeholder="For example: vendor remade it, no charge" />
            </Field>
            <DialogFooter>
              <Button variant="ghost" onClick={() => setClosing(null)}>
                Cancel
              </Button>
              <Button disabled={!outcome.trim() || close.isPending} onClick={() => close.mutate()}>
                {close.isPending && <Loader2 className="animate-spin" />} Close it
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      )}
    </section>
  );
}

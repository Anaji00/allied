'use client';

import { ask } from '@/lib/ask';
import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import { Loader2 } from 'lucide-react';
import { Field } from '@/components/data/filters';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { useAuth } from '@/context/AuthContext';
import { authFetch } from '@/lib/api';

type Item = { kind: string; ref: string; what: string; reason?: string; by?: string; at?: string };
type Page = { items: Item[]; total: number; note?: string };

async function call<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
  const res = await authFetch(`/api/v1/retire${path}`, {
    method,
    headers: body ? { 'Content-Type': 'application/json' } : undefined,
    body: body ? JSON.stringify(body) : undefined,
    cache: 'no-store',
  });
  const out = (await res.json().catch(() => null)) as (T & { detail?: unknown }) | null;
  if (!res.ok) throw new Error(typeof out?.detail === 'string' ? out.detail : `That didn’t work (${res.status}).`);
  return out as T;
}

/** For managers: hide test records (a test order, quote request or job) so they stop showing up. Nothing is deleted, it is recorded, and it can be put back. */
export function RetireTestRecords() {
  const { hasRole } = useAuth();
  const client = useQueryClient();
  const [reason, setReason] = useState('Test record');
  const cands = useQuery({
    queryKey: ['retire', 'candidates'],
    enabled: hasRole('MANAGER'),
    retry: false,
    queryFn: () => call<Page>('/candidates'),
  });
  const done = useQuery({ queryKey: ['retire', 'done'], enabled: hasRole('MANAGER'), retry: false, queryFn: () => call<Page>('') });
  const refresh = () => {
    void client.invalidateQueries({ queryKey: ['retire'] });
    void client.invalidateQueries();
  };
  const retire = useMutation({
    mutationFn: (i: Item) => call('', 'POST', { kind: i.kind, ref: i.ref, reason: reason.trim() }),
    onSuccess: () => {
      toast.success('Hidden. You can put it back below.');
      refresh();
    },
    onError: (e) => toast.error('That didn’t work', { description: e.message }),
  });
  const undo = useMutation({
    mutationFn: (i: Item) => call('/undo', 'POST', { kind: i.kind, ref: i.ref }),
    onSuccess: () => {
      toast.success('Put back');
      refresh();
    },
    onError: (e) => toast.error('That didn’t work', { description: e.message }),
  });
  if (!hasRole('MANAGER') || !cands.data) return null;
  const items = cands.data.items ?? [];
  const retired = done.data?.items ?? [];
  return (
    <section className="grid gap-3 rounded-lg border bg-card p-4" aria-label="Hide test records">
      <div className="grid gap-0.5">
        <h2 className="text-sm font-semibold">Test records</h2>
        <p className="text-xs text-muted-foreground">
          These look like test data. Hiding one takes it off the lists. Nothing is deleted, who did it and why is kept, and it can be put
          back.
        </p>
      </div>
      {items.length === 0 ? (
        <p className="text-[13px] text-muted-foreground">No test records found.</p>
      ) : (
        <>
          <Field label="Reason to keep with it">
            <Input className="max-w-sm" value={reason} onChange={(e) => setReason(e.target.value)} />
          </Field>
          <ul className="grid divide-y rounded-md border text-[13px]">
            {items.map((i) => (
              <li key={`${i.kind}-${i.ref}`} className="flex flex-wrap items-center gap-x-3 gap-y-1 px-3 py-1.5">
                <span className="text-xs text-muted-foreground">
                  {i.kind === 'rfq' ? 'Quote request' : i.kind === 'order' ? 'Order' : 'Job'}
                </span>
                <span className="font-medium">{i.ref}</span>
                <span className="text-muted-foreground">{i.what}</span>
                <Button
                  size="xs"
                  variant="outline"
                  className="ml-auto"
                  disabled={retire.isPending || !reason.trim()}
                  onClick={() => {
                    void ask(`Hide ${i.ref}? It comes off the lists. You can put it back.`).then((yes) => {
                      if (yes) retire.mutate(i);
                    });
                  }}
                >
                  {retire.isPending && retire.variables?.ref === i.ref && <Loader2 className="animate-spin" />} Hide it
                </Button>
              </li>
            ))}
          </ul>
        </>
      )}
      {retired.length > 0 && (
        <details className="text-xs">
          <summary className="cursor-pointer text-muted-foreground">Hidden so far ({retired.length})</summary>
          <ul className="mt-1 grid divide-y rounded-md border text-[13px]">
            {retired.map((i) => (
              <li key={`${i.kind}-${i.ref}`} className="flex flex-wrap items-center gap-x-3 px-3 py-1.5">
                <span className="font-medium">{i.ref}</span>
                <span className="text-muted-foreground">{i.what}</span>
                {i.reason && <span className="text-xs text-muted-foreground">Why: {i.reason}</span>}
                <Button size="xs" variant="ghost" className="ml-auto" disabled={undo.isPending} onClick={() => undo.mutate(i)}>
                  Put it back
                </Button>
              </li>
            ))}
          </ul>
        </details>
      )}
    </section>
  );
}

'use client';

import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Loader2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { useAuth } from '@/context/AuthContext';
import { authFetch } from '@/lib/api';
import { money } from '@/lib/format';
import type { Job } from './job-types';

type Order = { sales_order_number: string; customer?: string; customer_po_number?: string | null; quantity?: string[]; what?: string[] };
type Price = { vendor?: string | null; po_number?: string | null; unit_cost?: number | string | null; quantity?: number | string | null };
type Out = { orders: Order[]; past_vendor_prices: Price[] | null; note?: string };

/**
 * "Have we made this before?" Type part of the item name and see the earlier orders (and, for managers, what vendors charged).
 * It only looks things up. It never fills in a price for you.
 */
export function SeenBefore({ job }: { job: Job }) {
  const { hasRole } = useAuth();
  const [text, setText] = useState('');
  const [asked, setAsked] = useState('');
  const [shown, setShown] = useState(false);
  const [everyone, setEveryone] = useState(false);
  const q = useQuery({
    queryKey: ['lookup', 'repeat', everyone ? '' : (job.customer ?? ''), asked],
    enabled: asked.length >= 2 && hasRole('OPERATOR'),
    retry: false,
    queryFn: async () => {
      const res = await authFetch(
        `/api/v1/lookup/repeat-orders?customer=${encodeURIComponent(everyone ? '' : (job.customer ?? ''))}&item=${encodeURIComponent(asked)}&limit=15`,
        { cache: 'no-store' },
      ).catch(() => null);
      return res?.ok ? ((await res.json().catch(() => null)) as Out | null) : null;
    },
  });
  if (!hasRole('OPERATOR')) return null;
  // Out of the way until someone asks: most jobs are new work.
  if (!shown)
    return (
      <div>
        <Button size="sm" variant="ghost" onClick={() => setShown(true)}>
          Have we made this before?
        </Button>
      </div>
    );
  const d = q.data;
  return (
    <section className="grid gap-2 rounded-lg border bg-card p-4" aria-label="Have we made this before">
      <h2 className="text-sm font-semibold">Have we made this before?</h2>
      <form
        className="flex flex-wrap items-center gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          setAsked(text.trim());
        }}
      >
        <Input
          className="max-w-xs"
          aria-label="Part or item"
          placeholder="Part or item name"
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
        <Button type="submit" size="sm" variant="outline" disabled={text.trim().length < 2 || q.isFetching}>
          {q.isFetching && <Loader2 className="animate-spin" />} Look
        </Button>
        {job.customer && (
          <label className="flex items-center gap-1.5 text-xs text-muted-foreground">
            <input type="checkbox" checked={everyone} onChange={(e) => setEveryone(e.target.checked)} /> Look at every customer, not only{' '}
            {job.customer}
          </label>
        )}
      </form>
      {asked && !q.isFetching && !d && <p className="text-xs text-muted-foreground">The look-up isn’t available right now.</p>}
      {d && (
        <div className="grid gap-2 text-[13px]">
          {d.orders.length === 0 ? (
            <p className="text-muted-foreground">{d.note || 'No earlier order matches.'}</p>
          ) : (
            <ul className="grid divide-y rounded-md border">
              {d.orders.map((o) => (
                <li key={o.sales_order_number} className="flex flex-wrap gap-x-3 px-3 py-1.5">
                  <span className="font-medium">{o.sales_order_number}</span>
                  {o.customer_po_number && <span className="text-xs text-muted-foreground">their PO {o.customer_po_number}</span>}
                  <span className="text-xs text-muted-foreground">{(o.what ?? []).join('; ')}</span>
                  {o.quantity?.length ? <span className="ml-auto text-xs tabular-nums">qty {o.quantity.join(', ')}</span> : null}
                </li>
              ))}
            </ul>
          )}
          {d.past_vendor_prices && d.past_vendor_prices.length > 0 && (
            <div className="grid gap-1">
              <p className="text-xs font-medium text-muted-foreground">What vendors charged before (managers only)</p>
              <ul className="grid divide-y rounded-md border">
                {d.past_vendor_prices.map((p, i) => (
                  <li key={i} className="flex flex-wrap gap-x-3 px-3 py-1.5">
                    <span className="font-medium">{p.vendor ?? 'A vendor'}</span>
                    {p.po_number && <span className="text-xs text-muted-foreground">PO {p.po_number}</span>}
                    <span className="ml-auto text-xs tabular-nums">
                      {p.unit_cost != null ? `${money(p.unit_cost, 'USD')} each` : 'no price'}
                      {p.quantity != null ? ` · qty ${p.quantity}` : ''}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          )}
          <p className="text-xs text-muted-foreground">This is a look-up of earlier orders. It never fills in a price for you.</p>
        </div>
      )}
    </section>
  );
}

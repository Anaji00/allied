'use client';

import { useState } from 'react';
import { useMutation, useQuery } from '@tanstack/react-query';
import { toast } from 'sonner';
import { Loader2 } from 'lucide-react';
import { Field } from '@/components/data/filters';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { useAuth } from '@/context/AuthContext';
import { authFetch } from '@/lib/api';
import { day } from '@/lib/format';
import { T } from '@/components/t';

type Item = {
  shipment_id: number;
  reference: string;
  container_no?: string | null;
  forwarder?: string | null;
  forwarder_email?: string | null;
  forwarder_email_note?: string | null;
  destination?: string | null;
  delivered_on?: string | null;
  days_since_delivery?: number | null;
  has_pod?: boolean;
  has_freight_invoice?: boolean;
  next_step: 'chase_pod' | 'chase_freight_invoice' | 'add_inland_freight' | string;
  next_step_text?: string;
  invoice?: { customer?: string | null; invoice_sentence?: string | null } | null;
};
type Out = { total: number; items: Item[]; note?: string };

const GROUPS: [string, string][] = [
  ['chase_pod', 'Delivered, no proof of delivery yet'],
  ['chase_freight_invoice', 'Delivered, the freight invoice is missing'],
  ['add_inland_freight', 'Ready to add the delivery freight and invoice the customer'],
];

/** After a shipment is delivered: what is still missing before the customer can be invoiced. A draft to the forwarder is one press; nothing is sent. */
export function AfterDelivery({ hideEmpty = false }: { hideEmpty?: boolean } = {}) {
  const { hasRole } = useAuth();
  const [asking, setAsking] = useState<Item | null>(null);
  const [to, setTo] = useState('');
  const q = useQuery({
    queryKey: ['follow-ups', 'logistics'],
    enabled: hasRole('OPERATOR'),
    retry: false,
    refetchInterval: 120_000,
    queryFn: async () => {
      const res = await authFetch('/api/v1/follow-ups/logistics', { cache: 'no-store' }).catch(() => null);
      return res?.ok ? ((await res.json().catch(() => null)) as Out | null) : null;
    },
  });
  const make = useMutation({
    mutationFn: async (it: Item) => {
      const res = await authFetch(`/api/v1/follow-ups/logistics/${it.shipment_id}/draft`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ kind: it.next_step === 'chase_pod' ? 'pod' : 'freight_invoice', ...(to.trim() ? { to: to.trim() } : {}) }),
      });
      const body = (await res.json().catch(() => null)) as { detail?: unknown; subject?: string } | null;
      if (!res.ok) throw new Error(typeof body?.detail === 'string' ? body.detail : `That didn’t work (${res.status}).`);
      return body;
    },
    onSuccess: () => {
      toast.success('Draft to the forwarder is ready', { description: 'It is in Email, waiting for your OK. Nothing was sent.' });
      setAsking(null);
    },
    onError: (e) => toast.error('The draft was not made', { description: e.message }),
  });
  if (!hasRole('OPERATOR') || !q.data) return null;
  const items = q.data.items ?? [];
  if (hideEmpty && items.length === 0) return null;
  return (
    <section className="grid gap-3 rounded-lg border bg-card p-4" aria-label="After delivery">
      <h2 className="text-sm font-semibold">After delivery</h2>
      {items.length === 0 ? (
        <p className="text-[13px] text-muted-foreground">Nothing is waiting after delivery.</p>
      ) : (
        GROUPS.map(([key, title]) => {
          const list = items.filter((i) => i.next_step === key);
          if (list.length === 0) return null;
          return (
            <div key={key} className="grid gap-1">
              <p className="text-xs font-medium text-muted-foreground">
                {title} ({list.length})
              </p>
              <ul className="grid divide-y rounded-md border text-[13px]">
                {list.map((i) => (
                  <li key={i.shipment_id} className="flex flex-wrap items-center gap-x-3 gap-y-1 px-3 py-1.5">
                    <span className="font-medium">{i.reference}</span>
                    {i.container_no && <span className="text-xs text-muted-foreground">{i.container_no}</span>}
                    {i.forwarder && <span className="text-xs text-muted-foreground">{i.forwarder}</span>}
                    <span className="ml-auto text-xs text-muted-foreground">
                      {i.delivered_on ? `delivered ${day(i.delivered_on)}` : ''}
                      {i.days_since_delivery != null ? ` · ${i.days_since_delivery} day${i.days_since_delivery === 1 ? '' : 's'} ago` : ''}
                    </span>
                    {key !== 'add_inland_freight' ? (
                      <Button
                        size="xs"
                        variant="outline"
                        onClick={() => {
                          setTo(i.forwarder_email ?? '');
                          setAsking(i);
                        }}
                      >
                        Draft the request
                      </Button>
                    ) : (
                      <span className="text-xs text-muted-foreground">
                        {i.next_step_text ?? 'Add it on the sales order, then invoice.'}
                        {i.invoice?.invoice_sentence
                          ? ` How ${i.invoice.customer ?? 'this customer'} wants it: ${i.invoice.invoice_sentence}`
                          : ''}
                      </span>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          );
        })
      )}
      {asking && (
        <Dialog open onOpenChange={(o) => !o && setAsking(null)}>
          <DialogContent className="sm:max-w-md">
            <DialogHeader>
              <DialogTitle>Ask the forwarder</DialogTitle>
              <DialogDescription>
                A short request for the {asking.next_step === 'chase_pod' ? 'proof of delivery' : 'freight invoice'} on {asking.reference}.
                It names only the reference and container. You check it before it goes.
              </DialogDescription>
            </DialogHeader>
            <Field label="Forwarder’s email">
              <Input type="email" value={to} placeholder="Leave blank to use the address on file" onChange={(e) => setTo(e.target.value)} />
            </Field>
            {!to.trim() && asking.forwarder_email_note && <p className="text-xs text-warn">{asking.forwarder_email_note}</p>}
            <DialogFooter>
              <Button variant="ghost" onClick={() => setAsking(null)}>
                <T>Cancel</T>
              </Button>
              <Button disabled={(!to.trim() && !asking.forwarder_email) || make.isPending} onClick={() => make.mutate(asking)}>
                {make.isPending && <Loader2 className="animate-spin" />} Make the draft
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      )}
    </section>
  );
}

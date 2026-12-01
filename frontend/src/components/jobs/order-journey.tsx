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
import { cn } from '@/lib/utils';
import type { Job } from './job-types';

type Tranche = { seq: number; label: string; status: string };
type Schedule = { tranches?: Tranche[]; steps?: Tranche[] } | null;
type Gates = { status?: Record<string, { status?: string; passed?: boolean }> };
type Follow = { items?: { shipment_id: number; next_step: string }[] };

async function get<T>(path: string): Promise<T | null> {
  const res = await authFetch(path, { cache: 'no-store' }).catch(() => null);
  return res?.ok ? ((await res.json().catch(() => null)) as T | null) : null;
}

type Step = { key: string; label: string; done: boolean };

/**
 * Where one vendor order stands, from the vendor's deposit invoice to the customer's invoice, with the very next thing to do in words.
 * It reads what the app already knows (payment steps, the photo check, shipments, the after-delivery list) and writes nothing.
 */
function Journey({ job, po }: { job: Job; po: { id: number | string; po_number?: string | null; vendor: string; status?: string } }) {
  const jobId = Number(job.id);
  const { hasRole } = useAuth();
  const [handing, setHanding] = useState(false);
  const [email, setEmail] = useState('');
  const [note, setNote] = useState('');
  const handoff = useMutation({
    mutationFn: async () => {
      const res = await authFetch('/api/v1/shipments/forwarder-handoff-draft', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ po_id: Number(po.id), forwarder_email: email.trim(), ...(note.trim() ? { note: note.trim() } : {}) }),
      });
      const body = (await res.json().catch(() => null)) as { detail?: unknown; attached?: string[] } | null;
      if (res.status === 404) throw new Error('This isn’t switched on yet. Tell your administrator.');
      if (!res.ok) throw new Error(typeof body?.detail === 'string' ? body.detail : `That didn’t work (${res.status}).`);
      return body;
    },
    onSuccess: (r) => {
      toast.success('Draft to the forwarder is ready', {
        description: `${r?.attached?.length ? `Attached: ${r.attached.join(', ')}. ` : 'No packing list is attached yet. '}It is in Email, waiting for your OK. Nothing was sent.`,
      });
      setHanding(false);
    },
    onError: (e) => toast.error('The draft was not made', { description: e.message }),
  });
  const sched = useQuery({
    queryKey: ['journey', 'payments', po.id],
    retry: false,
    queryFn: () => get<Schedule>(`/api/v1/payments/po/${po.id}`),
  });
  const gates = useQuery({
    queryKey: ['gates', jobId],
    enabled: Number.isFinite(jobId),
    retry: false,
    queryFn: () => get<Gates>(`/api/v1/gates/job/${jobId}`),
  });
  const follow = useQuery({
    queryKey: ['follow-ups', 'logistics'],
    retry: false,
    queryFn: () => get<Follow>('/api/v1/follow-ups/logistics'),
  });
  const steps = sched.data?.tranches ?? sched.data?.steps ?? [];
  const deposit = steps[0];
  const hasSchedule = steps.length > 0;
  const depositPaid = deposit?.status === 'PAID';
  const photos = gates.data?.status?.['2'];
  const photosOk = Boolean(photos && (photos.passed || photos.status === 'APPROVED' || photos.status === 'OVERRIDDEN'));
  const ships = (job.shipments ?? []) as { id?: number; status?: string }[];
  const withForwarder = ships.length > 0;
  const delivered = ships.some((s) => /deliver|arrived|finish|closed/i.test(String(s.status ?? '')));
  const shipIds = new Set(ships.map((s) => Number(s.id)));
  const waitingDocs = (follow.data?.items ?? []).some((i) => shipIds.has(i.shipment_id) && i.next_step !== 'add_inland_freight');
  const readyToInvoice = (follow.data?.items ?? []).some((i) => shipIds.has(i.shipment_id) && i.next_step === 'add_inland_freight');
  const papersIn = delivered && !waitingDocs && !readyToInvoice;
  const invoiced = /closed/i.test(String(job.stage ?? ''));

  // The forwarder steps only exist for jobs that ship through a China forwarder (or when the server has not said how it ships).
  const needsForwarder = !job.fulfilment_path || job.fulfilment_path === 'CN_FREIGHT_FORWARDER';
  const list: Step[] = [
    { key: 'invoice', label: 'Vendor’s deposit invoice', done: hasSchedule },
    { key: 'deposit', label: 'Deposit paid', done: depositPaid },
    { key: 'make', label: 'Being made', done: photosOk || withForwarder || delivered },
    { key: 'photos', label: 'Photos approved', done: photosOk },
    ...(needsForwarder ? [{ key: 'forwarder', label: 'With the forwarder', done: withForwarder }] : []),
    { key: 'delivered', label: 'Delivered', done: delivered },
    { key: 'papers', label: 'Delivery papers in', done: papersIn || readyToInvoice || invoiced },
    { key: 'invoiced', label: 'Customer invoiced', done: invoiced },
  ];
  const current = list.findIndex((s) => !s.done);
  const NEXT: Record<string, string> = {
    invoice: 'Wait for the vendor’s invoice for the deposit, then set the payment steps on this job.',
    deposit: 'Record the deposit payment once it is wired. Some vendors will not start until it is paid.',
    make: 'The vendor is making it. Watch the promised date on the Vendors list.',
    photos: 'Ask the engineers to check the vendor’s photos of the finished part.',
    forwarder: 'Tell the forwarder: send the PO number, which vendor has it, and our packing list. Then add the shipment here.',
    delivered: 'Follow the forwarder’s weekly update until it is delivered.',
    papers: 'Ask for the proof of delivery and the freight invoice.',
    invoiced: 'Add the delivery freight to the sales order, turn it into the invoice and send it to the customer.',
  };
  const next =
    current === -1
      ? 'Everything on this order is done.'
      : readyToInvoice && list[current].key === 'papers'
        ? NEXT.invoiced
        : NEXT[list[current].key];
  return (
    <div className="grid gap-2 rounded-md border p-3">
      <p className="text-[13px] font-medium">
        {po.vendor}
        {po.po_number ? <span className="ml-2 font-normal text-muted-foreground">PO {po.po_number}</span> : null}
      </p>
      <ol className="flex flex-wrap gap-1.5 text-[11px]">
        {list.map((s, i) => (
          <li
            key={s.key}
            className={cn(
              'rounded-full border px-2 py-0.5',
              s.done && 'border-ok bg-ok-soft text-ok',
              !s.done && i === current && 'border-foreground font-medium',
              !s.done && i !== current && 'text-muted-foreground',
            )}
            aria-current={i === current ? 'step' : undefined}
          >
            {s.done ? '✓ ' : ''}
            {s.label}
          </li>
        ))}
      </ol>
      <p className="flex flex-wrap items-center gap-2 text-xs">
        <span>
          <span className="font-medium">Next: </span>
          {next}
        </span>
        {hasRole('OPERATOR') && needsForwarder && !withForwarder && (
          <Button size="xs" variant="outline" onClick={() => setHanding(true)}>
            Hand it to the forwarder
          </Button>
        )}
      </p>
      {handing && (
        <Dialog open onOpenChange={(o) => !o && setHanding(false)}>
          <DialogContent className="sm:max-w-md">
            <DialogHeader>
              <DialogTitle>Hand it to the forwarder</DialogTitle>
              <DialogDescription>
                A draft with the PO number, which vendor has it, and our packing list. It never names the customer. You check it before it
                goes. It works once the engineers have approved the photos.
              </DialogDescription>
            </DialogHeader>
            <Field label="Forwarder’s email">
              <Input type="email" value={email} onChange={(e) => setEmail(e.target.value)} />
            </Field>
            <Field label="A note (optional, no customer name)">
              <Input value={note} onChange={(e) => setNote(e.target.value)} />
            </Field>
            <DialogFooter>
              <Button variant="ghost" onClick={() => setHanding(false)}>
                Cancel
              </Button>
              <Button disabled={!email.trim() || handoff.isPending} onClick={() => handoff.mutate()}>
                {handoff.isPending && <Loader2 className="animate-spin" />} Make the draft
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      )}
    </div>
  );
}

/** One line of progress per vendor order on the job. */
export function OrderJourney({ job }: { job: Job }) {
  const pos = (job.purchase_orders ?? []).filter((p) => Number.isFinite(Number(p.id)));
  if (pos.length === 0) return null;
  return (
    <section className="grid gap-2 rounded-lg border bg-card p-4" aria-label="Where each vendor order stands">
      <h2 className="text-sm font-semibold">Where each vendor order stands</h2>
      {pos.map((p) => (
        <Journey key={String(p.id)} job={job} po={p} />
      ))}
    </section>
  );
}

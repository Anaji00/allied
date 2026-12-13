'use client';

import { useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { toast } from 'sonner';
import { Loader2, Plus, Trash2 } from 'lucide-react';
import { Field, NativeSelect } from '@/components/data/filters';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import { useAuth } from '@/context/AuthContext';
import { T } from '@/components/t';
import { money } from '@/lib/format';
import { type Job } from './job-types';
import { call } from './quote-api';

type Draft = {
  description: string;
  quantity: string;
  unit_cost: string;
  vendor: string;
  origin: '' | 'US' | 'NON_US';
  weight: string;
  freight_override: string;
  freight_note: string;
  origin_note: string;
};
const BLANK: Draft = {
  description: '',
  quantity: '1',
  unit_cost: '',
  vendor: '',
  origin: '',
  weight: '',
  freight_override: '',
  freight_note: '',
  origin_note: '',
};

/** Start a sheet: type the items, or paste the vendor's quote and Jane's freight reply to read them. Everything read is checked by a person. */
export function NewSheet({
  job,
  rfqId,
  initialText = '',
  onClose,
  onMade,
}: {
  job?: Job;
  rfqId?: number;
  initialText?: string;
  onClose: () => void;
  onMade: (id: number) => void;
}) {
  const { hasRole } = useAuth();
  const [items, setItems] = useState<Draft[]>([{ ...BLANK }]);
  const [quoteText, setQuoteText] = useState('');
  const [freightText, setFreightText] = useState('');
  const [freight, setFreight] = useState('');
  const [candidates, setCandidates] = useState<{ label: string; amount: string }[]>([]);
  const [read, setRead] = useState(false);
  const [requestText, setRequestText] = useState(initialText);
  const [requestNote, setRequestNote] = useState<string | null>(null);
  const set = (i: number, patch: Partial<Draft>) => setItems((cur) => cur.map((x, j) => (j === i ? { ...x, ...patch } : x)));

  const readQuote = useMutation({
    mutationFn: () =>
      call<{ lines: { description: string; quantity: string; unit_cost: string }[]; warnings?: string[] }>('/read-vendor-quote', 'POST', {
        text: quoteText,
      }),
    onSuccess: (r) => {
      if (r.lines.length)
        setItems(
          r.lines.map((l) => ({ ...BLANK, description: l.description, quantity: String(l.quantity), unit_cost: String(l.unit_cost) })),
        );
      setRead(true);
      (r.warnings ?? []).forEach((w) => toast.warning(w));
      if (!r.lines.length) toast.message('No lines could be read. Type them in.');
    },
    onError: (e) => toast.error('It could not be read', { description: e.message }),
  });
  const readRequest = useMutation({
    mutationFn: () =>
      call<{
        items: { quantity: string; description: string }[];
        message?: string;
        nothing_to_read?: boolean;
        can_draft_vendor_request?: boolean;
      }>('/read-request', 'POST', { text: requestText }),
    onSuccess: (r) => {
      setRequestNote(r.message ?? null);
      // Only fills the rows below for a person to check and change; nothing is saved until they save the sheet.
      if (r.items?.length) setItems(r.items.map((l) => ({ ...BLANK, description: l.description, quantity: String(l.quantity) })));
    },
    onError: (e) => toast.error('It could not be read', { description: e.message }),
  });
  const readFreight = useMutation({
    mutationFn: () =>
      call<{ amount: string | null; candidates: { label: string; amount: string }[] }>('/read-freight', 'POST', { text: freightText }),
    onSuccess: (r) => {
      if (r.amount) setFreight(String(r.amount));
      setCandidates(r.amount ? [] : (r.candidates ?? []));
      if (!r.amount && !(r.candidates ?? []).length) toast.message('No amount could be read. Type it in.');
    },
    onError: (e) => toast.error('It could not be read', { description: e.message }),
  });
  // The server needs a unit cost on every item when the sheet is saved; an unknown tariff or freight can stay blank, an unknown price cannot.
  const named = items.filter((x) => x.description.trim());
  // Prices are never reformatted for the person; a figure the app cannot read is pointed out instead.
  const badCost = items.some((x) => x.unit_cost.trim() !== '' && !(Number(x.unit_cost) >= 0));
  const ready =
    named.length > 0 &&
    named.every(
      (x) =>
        x.unit_cost.trim() !== '' &&
        Number(x.unit_cost) >= 0 &&
        // A freight share typed by hand needs a reason of a few words.
        (x.freight_override.trim() === '' || x.freight_note.trim().length >= 4),
    );
  const make = useMutation({
    mutationFn: () =>
      call<{ id: number }>('/', 'POST', {
        ...(job ? { job_id: Number(job.id) } : { rfq_id: rfqId }),
        freight: freight.trim() || null,
        items: items
          .filter((x) => x.description.trim())
          .map((x) => ({
            description: x.description.trim(),
            quantity: Number(x.quantity) || 1,
            unit_cost: x.unit_cost.trim(),
            ...(x.vendor.trim() ? { vendor: x.vendor.trim() } : {}),
            ...(x.origin ? { origin: x.origin } : {}),
            ...(x.origin && x.origin_note.trim() ? { origin_note: x.origin_note.trim() } : {}),
            ...(x.weight.trim() ? { weight: x.weight.trim() } : {}),
            ...(x.freight_override.trim() ? { freight_override: x.freight_override.trim(), freight_note: x.freight_note.trim() } : {}),
            ...(read ? { check: 'needs a person to confirm' } : {}),
          })),
      }),
    onSuccess: (r) => {
      toast.success('Quote sheet made', { description: 'Check the figures, then choose a price for each item.' });
      onMade(r.id);
    },
    onError: (e) => toast.error('The sheet was not made', { description: e.message }),
  });
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-h-[90svh] overflow-y-auto sm:max-w-3xl">
        <DialogHeader>
          <DialogTitle>New quote sheet</DialogTitle>
          <DialogDescription>
            Type each item, or paste the vendor’s quote to read it. Anything read is marked for a person to confirm. Freight to the port is
            part of the cost; the delivery freight inside the US is not in the quote.
          </DialogDescription>
        </DialogHeader>
        <div className="grid gap-3">
          <Field label="Paste the customer’s request to read the items from it (optional)">
            <Textarea rows={3} value={requestText} onChange={(e) => setRequestText(e.target.value)} />
          </Field>
          <div className="flex flex-wrap items-center gap-2">
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={!requestText.trim() || readRequest.isPending}
              onClick={() => readRequest.mutate()}
            >
              {readRequest.isPending && <Loader2 className="animate-spin" />} Read the request
            </Button>
            {requestNote && <span className="text-xs text-muted-foreground">{requestNote} Nothing is saved until you save the sheet.</span>}
          </div>
          <Field label="Paste the vendor’s quote (optional)">
            <Textarea rows={3} value={quoteText} onChange={(e) => setQuoteText(e.target.value)} />
          </Field>
          <Button
            type="button"
            size="sm"
            variant="outline"
            className="justify-self-start"
            disabled={!quoteText.trim() || readQuote.isPending}
            onClick={() => readQuote.mutate()}
          >
            {readQuote.isPending && <Loader2 className="animate-spin" />} Read the quote
          </Button>
          <div className="grid gap-2">
            <div
              className="grid grid-cols-[minmax(0,2fr)_4rem_6rem_minmax(0,1fr)_7rem_5rem_auto] gap-2 text-xs font-medium text-muted-foreground"
              aria-hidden
            >
              <span>Item</span>
              <span>Qty</span>
              <span>Unit cost</span>
              <span>Vendor</span>
              <span>Made in</span>
              <span>Weight</span>
              <span />
            </div>
            {items.map((x, i) => (
              <div key={i} className="grid grid-cols-[minmax(0,2fr)_4rem_6rem_minmax(0,1fr)_7rem_5rem_auto] items-center gap-2">
                <Input aria-label="Item" value={x.description} onChange={(e) => set(i, { description: e.target.value })} />
                <Input
                  aria-label="Quantity"
                  inputMode="numeric"
                  value={x.quantity}
                  onChange={(e) => set(i, { quantity: e.target.value })}
                />
                <Input
                  aria-label="Unit cost"
                  inputMode="decimal"
                  value={x.unit_cost}
                  onChange={(e) => set(i, { unit_cost: e.target.value })}
                />
                <Input aria-label="Vendor" value={x.vendor} onChange={(e) => set(i, { vendor: e.target.value })} />
                <NativeSelect aria-label="Made in" value={x.origin} onChange={(e) => set(i, { origin: e.target.value as Draft['origin'] })}>
                  <option value="">Look it up</option>
                  <option value="US">US</option>
                  <option value="NON_US">Outside the US</option>
                </NativeSelect>
                <Input
                  aria-label="Total weight"
                  inputMode="decimal"
                  value={x.weight}
                  onChange={(e) => set(i, { weight: e.target.value })}
                />
                <Button
                  type="button"
                  size="icon-xs"
                  variant="ghost"
                  aria-label="Remove this item"
                  onClick={() => setItems((c) => (c.length > 1 ? c.filter((_, j) => j !== i) : c))}
                >
                  <Trash2 />
                </Button>
                {x.origin && hasRole('MANAGER') && (
                  <Input
                    className="col-span-full"
                    aria-label="Why the origin differs from the vendor’s country"
                    placeholder="If this origin differs from the vendor’s country, say why (managers only)"
                    value={x.origin_note}
                    onChange={(e) => set(i, { origin_note: e.target.value })}
                  />
                )}
                <details className="col-span-full text-xs text-muted-foreground">
                  <summary className="cursor-pointer">Type this item’s freight by hand (optional)</summary>
                  <div className="mt-1 grid gap-2 sm:grid-cols-[8rem_minmax(0,1fr)]">
                    <Input
                      aria-label="Freight share for this item, in dollars"
                      placeholder="Freight, $"
                      inputMode="decimal"
                      value={x.freight_override}
                      onChange={(e) => set(i, { freight_override: e.target.value })}
                    />
                    <Input
                      aria-label="Why this freight share"
                      placeholder="Why (required with a typed share)"
                      value={x.freight_note}
                      onChange={(e) => set(i, { freight_note: e.target.value })}
                    />
                  </div>
                </details>
              </div>
            ))}
            <Button
              type="button"
              size="xs"
              variant="ghost"
              className="justify-self-start"
              onClick={() => setItems((c) => [...c, { ...BLANK }])}
            >
              <Plus /> Add an item
            </Button>
          </div>
          <Field label="Paste the forwarder’s freight reply (optional)">
            <Textarea rows={2} value={freightText} onChange={(e) => setFreightText(e.target.value)} />
          </Field>
          <div className="flex flex-wrap items-end gap-2">
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={!freightText.trim() || readFreight.isPending}
              onClick={() => readFreight.mutate()}
            >
              {readFreight.isPending && <Loader2 className="animate-spin" />} Read the freight
            </Button>
            <Field label="Freight to the port (blank = not known yet)">
              <Input inputMode="decimal" className="w-40" value={freight} onChange={(e) => setFreight(e.target.value)} />
            </Field>
          </div>
          {candidates.length > 0 && (
            <p className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
              Which one is the freight?
              {candidates.map((c, i) => (
                <Button key={i} type="button" size="xs" variant="outline" onClick={() => setFreight(String(c.amount))}>
                  {c.label}: {money(c.amount, 'USD')}
                </Button>
              ))}
            </p>
          )}
        </div>
        <DialogFooter>
          <Button variant="ghost" onClick={onClose}>
            <T>Cancel</T>
          </Button>
          {named.length > 0 && !ready && (
            <span className="mr-auto self-center text-xs text-muted-foreground">
              {badCost ? 'A unit cost has to be digits and a point, for example 12.50.' : 'Give the unit cost for every item first.'}
            </span>
          )}
          <Button disabled={!ready || make.isPending} onClick={() => make.mutate()}>
            {make.isPending && <Loader2 className="animate-spin" />} Make the sheet
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

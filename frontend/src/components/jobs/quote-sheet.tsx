'use client';

import { ask } from '@/lib/ask';
import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import { Download, Loader2, Plus } from 'lucide-react';
import { Field } from '@/components/data/filters';
import { ToneBadge } from '@/components/data/tone-badge';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { useAuth } from '@/context/AuthContext';
import { InlineCell } from '@/components/data/inline-cell';
import { authFetch } from '@/lib/api';
import { dateTime, money } from '@/lib/format';
import { downloadBlob, type Job } from './job-types';
import { BASE, call } from './quote-api';
import { NewSheet } from './new-sheet';
import { T } from '@/components/t';

type Option = { name: string; multiplier: string; price: string | null };
type Item = {
  item: number;
  description: string;
  vendor?: string | null;
  quantity: string | number;
  unit_cost?: string | null;
  part_cost?: string | null;
  origin?: string | null;
  tariff?: string | null;
  freight_share?: string | null;
  total_cost?: string | null;
  options: Option[];
  firm: boolean;
  excludes?: string[];
  note?: string | null;
  picked?: string | boolean | null;
  picked_by?: string | null;
  picked_price?: string | null;
  price_overridden?: boolean;
  price_note?: string | null;
  needs_confirm?: boolean;
  confirmed_by?: string | null;
  freight_typed?: boolean;
  freight_note?: string | null;
  /** Set when the typed origin differs from the vendor's country: the server's plain sentence. */
  origin_conflict?: string | null;
};
type Sheet = {
  /** Which copy of the sheet was on screen: an edit made on an out-of-date copy is refused with a plain sentence. */
  version?: string | number | null;
  id: number;
  status: 'DRAFT' | 'APPROVED' | string;
  note?: string | null;
  items: Item[];
  all_firm: boolean;
  ready_to_approve: boolean;
  approved_by?: string | null;
  approved_at?: string | null;
  notes?: string[];
  reminder?: string | null;
  can_pick: boolean;
  can_see_costs: boolean;
  history?: { at: string; by: string; what: string }[];
  freight?: string | null;
  freight_basis?: string | null;
  tax_percent?: string | null;
  totals?: { total_cost?: string | null; options?: { multiplier: string; price: string | null }[] };
};
type Row = { id: number; status: string; items: number; created_by?: string; created_at?: string; total_cost?: string | null };

const usd = (v?: string | null) => (v == null ? 'unknown' : money(v, 'USD'));

/** The quote for a job, one row per item with the three prices to choose from. Cost, tariff and freight show only to people allowed to see them. */
export function QuoteSheetCard({ job }: { job: Job }) {
  const { hasRole } = useAuth();
  const client = useQueryClient();
  const [open, setOpen] = useState<number | null>(null);
  const [making, setMaking] = useState(false);
  const list = useQuery({
    queryKey: ['quote-sheets', job.id],
    enabled: hasRole('OPERATOR'),
    retry: false,
    queryFn: () => call<{ sheets: Row[] }>(`/?job_id=${encodeURIComponent(String(job.id))}`),
  });
  if (!hasRole('OPERATOR')) return null;
  const errStatus = (list.error as (Error & { status?: number }) | null)?.status;
  if (list.error && errStatus === 404) return null;
  if (list.error) {
    return (
      <section className="grid gap-2 rounded-lg border bg-card p-4" aria-label="Quote sheet">
        <h2 className="text-sm font-semibold">Quote sheet</h2>
        <p className="text-xs text-bad">Couldn’t load quote sheets. Try refreshing.</p>
        <Button size="xs" variant="outline" className="justify-self-start" onClick={() => void list.refetch()}>
          Try again
        </Button>
      </section>
    );
  }
  const sheets = list.data?.sheets ?? [];
  return (
    <section className="grid gap-3 rounded-lg border bg-card p-4" aria-label="Quote sheet">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="text-sm font-semibold">Quote sheet</h2>
        <span className="text-xs text-muted-foreground">Each item priced three ways. All in US dollars.</span>
        <Button size="xs" variant="outline" className="ml-auto" onClick={() => setMaking(true)}>
          <Plus /> New quote sheet
        </Button>
      </div>
      {list.isPending && <p className="text-xs text-muted-foreground">Looking…</p>}
      {!list.isPending && sheets.length === 0 && <p className="text-[13px] text-muted-foreground">No quote sheet for this job yet.</p>}
      {sheets.map((r) => (
        <div key={r.id} className="grid gap-2 rounded-md border p-3">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[13px]">
            <span className="font-medium">Sheet {r.id}</span>
            <ToneBadge tone={r.status === 'APPROVED' ? 'ok' : 'neutral'}>{r.status === 'APPROVED' ? 'Approved' : 'Draft'}</ToneBadge>
            <span className="text-xs text-muted-foreground">
              {r.items} item{r.items === 1 ? '' : 's'}
              {r.created_at ? ` · made ${dateTime(r.created_at)}` : ''}
            </span>
            {r.total_cost != null && <span className="text-xs tabular-nums">cost {usd(r.total_cost)}</span>}
            <Button size="xs" variant="ghost" className="ml-auto" onClick={() => setOpen(open === r.id ? null : r.id)}>
              {open === r.id ? 'Close' : 'Open'}
            </Button>
          </div>
          {open === r.id && <SheetView id={r.id} onChanged={() => void client.invalidateQueries({ queryKey: ['quote-sheets', job.id] })} />}
        </div>
      ))}
      {making && (
        <NewSheet
          job={job}
          onClose={() => setMaking(false)}
          onMade={(id) => {
            setMaking(false);
            setOpen(id);
            void client.invalidateQueries({ queryKey: ['quote-sheets', job.id] });
          }}
        />
      )}
    </section>
  );
}

function SheetView({ id, onChanged }: { id: number; onChanged: () => void }) {
  const { hasRole } = useAuth();
  const client = useQueryClient();
  const q = useQuery({ queryKey: ['quote-sheet', id], retry: false, queryFn: () => call<Sheet>(`/${id}`) });
  const [hand, setHand] = useState<Item | null>(null);
  const [handPrice, setHandPrice] = useState('');
  const [handNote, setHandNote] = useState('');
  const [editing, setEditing] = useState<{ freight: string; note: string } | null>(null);
  const done = (s: Sheet) => {
    client.setQueryData(['quote-sheet', id], s);
    onChanged();
  };
  const act = useMutation({
    mutationFn: ({ path, body }: { path: string; body?: unknown }) => call<Sheet>(path, 'POST', body ?? {}),
    onSuccess: done,
    onError: (e) => toast.error('That didn’t work', { description: e.message }),
  });
  const edit = useMutation({
    mutationFn: (b: { freight: string | null; note: string }) => call<Sheet>(`/${id}`, 'PUT', b),
    onSuccess: (r) => {
      done(r);
      setEditing(null);
      toast.success('The sheet was changed', { description: 'If the prices changed, choose them again.' });
    },
    onError: (e) => toast.error('That didn’t work', { description: e.message }),
  });
  if (q.isPending) return <p className="text-xs text-muted-foreground">Looking…</p>;
  if (q.error || !q.data) return <p className="text-xs text-bad">{(q.error as Error | null)?.message ?? 'The sheet could not be read.'}</p>;
  const s = q.data;
  const locked = s.status === 'APPROVED';
  // A draft sheet can be changed where it sits; an approved one is frozen (open it again first). Costs are only editable by people who can see them.
  const editable = !locked && hasRole('OPERATOR');
  const saveItem = async (n: number, patch: Record<string, string>) => {
    try {
      done(await call<Sheet>(`/${id}/items/${n}`, 'PATCH', { version: s.version, ...patch }));
    } catch (e) {
      void client.invalidateQueries({ queryKey: ['quote-sheet', id] });
      throw e;
    }
  };
  const multipliers = (s.items[0]?.options ?? []).map((o) => o.name);
  return (
    <div className="grid gap-3 text-[13px]">
      {s.reminder && <p className="rounded-md bg-info-soft px-3 py-2 text-xs">{s.reminder}</p>}
      {(s.notes ?? []).map((n, i) => (
        <p key={i} className="rounded-md bg-warn-soft px-3 py-2 text-xs text-warn">
          {n}
        </p>
      ))}
      <div className="overflow-x-auto rounded-md border">
        <table className="w-full text-xs">
          <thead className="text-left text-muted-foreground">
            <tr>
              <th className="px-2 py-1 font-medium">Item</th>
              <th className="px-2 py-1 text-right font-medium">Qty</th>
              {s.can_see_costs && <th className="px-2 py-1 text-right font-medium">Part cost</th>}
              {s.can_see_costs && <th className="px-2 py-1 text-right font-medium">Duty (tariff)</th>}
              {s.can_see_costs && <th className="px-2 py-1 text-right font-medium">Freight</th>}
              {s.can_see_costs && <th className="px-2 py-1 text-right font-medium">Total cost</th>}
              {multipliers.map((m) => (
                <th key={m} className="px-2 py-1 text-right font-medium">
                  Selling price ({m} × cost)
                </th>
              ))}
              <th className="px-2 py-1 font-medium">Status</th>
            </tr>
          </thead>
          <tbody>
            {s.items.map((it) => {
              const chosen = typeof it.picked === 'string' ? it.picked : null;
              return (
                <tr key={it.item} className="border-t align-top">
                  <td className="px-2 py-1.5">
                    <span className="font-medium">{it.description}</span>
                    {it.vendor && <span className="block text-muted-foreground">{it.vendor}</span>}
                    {it.note && <span className="block text-muted-foreground">{it.note}</span>}
                  </td>
                  <td className="px-2 py-1.5 text-right tabular-nums">
                    {editable ? (
                      <InlineCell
                        label={`quantity of ${it.description}`}
                        value={String(it.quantity)}
                        save={(t) => saveItem(it.item, { quantity: t })}
                      />
                    ) : (
                      it.quantity
                    )}
                  </td>
                  {s.can_see_costs && (
                    <td className="px-2 py-1.5 text-right tabular-nums">
                      {editable ? (
                        <InlineCell
                          label={`cost of one ${it.description}`}
                          value={String(it.unit_cost ?? '')}
                          shown={`${usd(it.part_cost)} (${it.unit_cost != null ? usd(String(it.unit_cost)) : '–'} each)`}
                          save={(t) => saveItem(it.item, { unit_cost: t })}
                        />
                      ) : (
                        usd(it.part_cost)
                      )}
                    </td>
                  )}
                  {s.can_see_costs && <td className="px-2 py-1.5 text-right tabular-nums">{usd(it.tariff)}</td>}
                  {s.can_see_costs && <td className="px-2 py-1.5 text-right tabular-nums">{usd(it.freight_share)}</td>}
                  {s.can_see_costs && <td className="px-2 py-1.5 text-right font-medium tabular-nums">{usd(it.total_cost)}</td>}
                  {(it.options ?? []).map((o) => {
                    const on = chosen === o.multiplier;
                    return (
                      <td key={o.name} className="px-2 py-1.5 text-right tabular-nums">
                        <span className={on ? 'font-semibold text-ok' : it.firm ? '' : 'text-muted-foreground'}>{usd(o.price)}</span>
                        {s.can_pick && !locked && (
                          <Button
                            size="xs"
                            variant={on ? 'default' : 'outline'}
                            className="mt-1 ml-1"
                            disabled={act.isPending || (!it.firm && !on) || it.needs_confirm}
                            title={
                              !it.firm ? 'Not final: a figure is still unknown' : it.needs_confirm ? 'Confirm the figures first' : undefined
                            }
                            onClick={() =>
                              act.mutate({ path: `/${id}/pick`, body: { item: it.item, multiplier: on ? null : o.multiplier } })
                            }
                          >
                            {on ? 'Chosen' : 'Choose'}
                          </Button>
                        )}
                      </td>
                    );
                  })}
                  <td className="px-2 py-1.5">
                    {!it.firm && (
                      <ToneBadge tone="warn">
                        Not final{it.excludes?.length ? `: ${it.excludes.join(' and ')} still unknown` : ''}
                      </ToneBadge>
                    )}
                    {it.needs_confirm && <ToneBadge tone="warn">Needs a person to confirm</ToneBadge>}
                    {it.firm && !it.needs_confirm && <ToneBadge tone="ok">Firm</ToneBadge>}
                    {chosen && it.picked_by && <span className="mt-0.5 block text-muted-foreground">Chosen by {it.picked_by}</span>}
                    {it.freight_typed && (
                      <span className="mt-0.5 block">
                        <ToneBadge tone="info">Freight typed by hand</ToneBadge>
                        {it.freight_note && <span className="block text-muted-foreground">{it.freight_note}</span>}
                      </span>
                    )}
                    {it.price_overridden && (
                      <span className="mt-0.5 block">
                        <ToneBadge tone="info">Price set by hand</ToneBadge>
                        {it.picked_price ? ` ${usd(it.picked_price)}` : ''}
                        {it.price_note && <span className="block text-muted-foreground">{it.price_note}</span>}
                      </span>
                    )}
                    {s.can_pick && !locked && chosen && (
                      <Button
                        size="xs"
                        variant="ghost"
                        className="mt-0.5"
                        onClick={() => {
                          setHand(it);
                          setHandPrice(it.price_overridden && it.picked_price ? String(it.picked_price) : '');
                          setHandNote(it.price_note ?? '');
                        }}
                      >
                        Set the price by hand…
                      </Button>
                    )}
                    {it.picked === true && <span className="mt-0.5 block text-muted-foreground">A price is chosen</span>}
                    {it.origin_conflict && (
                      <span className="mt-0.5 block rounded bg-warn-soft px-1.5 py-1 text-warn">
                        <span className="font-medium">Origin differs from the vendor’s country. </span>
                        {it.origin_conflict}
                      </span>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {s.can_see_costs && s.totals && (
        <p className="text-xs text-muted-foreground">
          Total cost {usd(s.totals.total_cost)}
          {s.tax_percent ? ` (includes +${s.tax_percent}% Allied tax)` : ''}
          {s.freight
            ? ` · freight ${usd(s.freight)}${s.freight_basis ? ` shared by ${s.freight_basis}` : ''}`
            : ' · freight not entered yet'}
        </p>
      )}
      <div className="flex flex-wrap items-center gap-2">
        {!locked && s.items.some((i) => i.needs_confirm) && hasRole('OPERATOR') && (
          <Button size="sm" variant="outline" disabled={act.isPending} onClick={() => act.mutate({ path: `/${id}/confirm` })}>
            I checked these figures
          </Button>
        )}
        {!locked && hasRole('OPERATOR') && (
          <Button size="sm" variant="outline" onClick={() => setEditing({ freight: s.freight ?? '', note: s.note ?? '' })}>
            Change freight or note
          </Button>
        )}
        {!locked && s.can_pick && (
          <div className="flex flex-wrap items-center gap-2">
            <Button
              size="sm"
              disabled={!s.ready_to_approve || act.isPending}
              onClick={async () => {
                if (await ask('Approve this quote sheet? It is locked after this.')) act.mutate({ path: `/${id}/approve` });
              }}
            >
              {act.isPending && <Loader2 className="animate-spin" />} Approve the sheet
            </Button>
            {!s.ready_to_approve && (
              <span className="max-w-prose text-xs text-muted-foreground">
                Next step: confirm figures and choose a price for every item, then approve to unlock the Customer PDF.
              </span>
            )}
          </div>
        )}
        {locked && (
          <>
            <QuoteOutputs id={id} />
            <ToneBadge tone="ok">Approved{s.approved_by ? ` by ${s.approved_by}` : ''}</ToneBadge>
            {hasRole('MANAGER') && (
              <Button
                size="sm"
                variant="outline"
                onClick={() => {
                  const reason = window.prompt('Why does this approved sheet need to be opened again? Write the reason.');
                  if (reason && reason.trim()) act.mutate({ path: `/${id}/reopen`, body: { reason: reason.trim() } });
                }}
              >
                Open it again…
              </Button>
            )}
          </>
        )}
        {s.can_see_costs && (
          <Button
            size="sm"
            variant="ghost"
            onClick={() =>
              void downloadBlob(`${BASE}/${id}/xlsx`, `quote-sheet-${id}.xlsx`).catch((e: Error) =>
                toast.error('It could not be downloaded', { description: e.message }),
              )
            }
          >
            <Download /> Excel
          </Button>
        )}
      </div>
      {editing && (
        <Dialog open onOpenChange={(o) => !o && setEditing(null)}>
          <DialogContent className="sm:max-w-md">
            <DialogHeader>
              <DialogTitle>Change freight or note</DialogTitle>
              <DialogDescription>
                The items stay as they are. If the freight changes the prices, the chosen prices are cleared and must be chosen again. An
                approved sheet has to be opened again first.
              </DialogDescription>
            </DialogHeader>
            <Field label="Freight for the whole order, in dollars (blank if not known)">
              <Input inputMode="decimal" value={editing.freight} onChange={(e) => setEditing({ ...editing, freight: e.target.value })} />
            </Field>
            <Field label="Note">
              <Input value={editing.note} onChange={(e) => setEditing({ ...editing, note: e.target.value })} />
            </Field>
            <DialogFooter>
              <Button variant="ghost" onClick={() => setEditing(null)}>
                <T>Cancel</T>
              </Button>
              <Button
                disabled={edit.isPending}
                onClick={() => edit.mutate({ freight: editing.freight.trim() || null, note: editing.note })}
              >
                {edit.isPending && <Loader2 className="animate-spin" />} <T>Save</T>
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      )}
      {hand && (
        <Dialog open onOpenChange={(o) => !o && setHand(null)}>
          <DialogContent className="sm:max-w-md">
            <DialogHeader>
              <DialogTitle>Set the price by hand</DialogTitle>
              <DialogDescription>
                For “{hand.description}”. A price you set yourself replaces the chosen one. Say why; it is kept with the sheet. It can be at
                most three times the chosen option.
              </DialogDescription>
            </DialogHeader>
            <Field
              label={Number(hand.quantity) > 1 ? `Total line price for all ${hand.quantity}, in dollars` : 'Total line price, in dollars'}
            >
              <Input inputMode="decimal" value={handPrice} onChange={(e) => setHandPrice(e.target.value)} />
            </Field>
            <Field label="Why (required)">
              <Input value={handNote} onChange={(e) => setHandNote(e.target.value)} />
            </Field>
            <DialogFooter>
              <Button variant="ghost" onClick={() => setHand(null)}>
                <T>Cancel</T>
              </Button>
              <Button
                disabled={!handPrice.trim() || !handNote.trim() || act.isPending}
                onClick={() => {
                  act.mutate({
                    path: `/${id}/pick`,
                    body: {
                      item: hand.item,
                      multiplier: typeof hand.picked === 'string' ? hand.picked : null,
                      price: handPrice.trim(),
                      note: handNote.trim(),
                    },
                  });
                  setHand(null);
                }}
              >
                Save the price
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      )}
      {(s.history ?? []).length > 0 && (
        <details className="text-xs text-muted-foreground">
          <summary className="cursor-pointer">What happened to this sheet</summary>
          <ul className="mt-1 grid gap-0.5">
            {s.history!.map((h, i) => (
              <li key={i}>
                {dateTime(h.at)} · {h.by}: {h.what}
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}

type SageQuote = {
  header: { customer?: string; quote_reference?: string; date?: string; good_thru?: string; terms?: string };
  lines: { item: number; description: string; quantity: string | number; unit_price: string; amount: string }[];
  total: string;
  reminder?: string;
  paste_ready?: boolean;
  unmapped_items?: { item: number | string; item_id?: string; description?: string; reason?: string }[];
};

/** What an approved sheet becomes: the customer's quote PDF, a draft email to the customer, and the quote laid out for Sage 50. */
function QuoteOutputs({ id }: { id: number }) {
  const [sage, setSage] = useState(false);
  const draft = useMutation({
    mutationFn: () => call<{ to: string; subject: string }>(`/${id}/email-draft`, 'POST', {}),
    onSuccess: (r) =>
      toast.success('Draft email to the customer is ready', {
        description: `To ${r.to}. The PDF is attached when you approve it in Email. Nothing was sent.`,
      }),
    onError: (e) => toast.error('The draft was not made', { description: e.message }),
  });
  const sheet = useQuery({
    queryKey: ['sage-quote', id],
    enabled: sage,
    retry: false,
    queryFn: () => call<SageQuote>(`/${id}/sage-quote`),
  });
  return (
    <>
      <Button
        size="sm"
        variant="outline"
        onClick={() =>
          void downloadBlob(`${BASE}/${id}/quote.pdf`, `quote-${id}.pdf`).catch((e: Error) =>
            toast.error('The quote could not be opened', { description: e.message }),
          )
        }
      >
        <Download /> Customer quote (PDF)
      </Button>
      <Button size="sm" variant="outline" disabled={draft.isPending} onClick={() => draft.mutate()}>
        {draft.isPending && <Loader2 className="animate-spin" />} Draft the email to the customer
      </Button>
      <Button size="sm" variant="outline" onClick={() => setSage(true)}>
        Quote laid out for Sage
      </Button>
      {sage && (
        <Dialog open onOpenChange={(o) => !o && setSage(false)}>
          <DialogContent className="max-h-[90svh] overflow-y-auto sm:max-w-2xl">
            <DialogHeader>
              <DialogTitle>The quote, in the order of Sage’s Quotes screen</DialogTitle>
              <DialogDescription>Type or paste it into Sage yourself. Nothing is written into Sage from here.</DialogDescription>
            </DialogHeader>
            {sheet.isPending && <p className="text-xs text-muted-foreground">Looking…</p>}
            {sheet.error && <p className="text-sm text-bad">{(sheet.error as Error).message}</p>}
            {sheet.data && (
              <div className="grid gap-3 text-[13px]">
                <dl className="grid grid-cols-[max-content_minmax(0,1fr)] gap-x-4 gap-y-1">
                  {(
                    [
                      ['Customer', sheet.data.header.customer],
                      ['Quote number', sheet.data.header.quote_reference],
                      ['Date', sheet.data.header.date],
                      ['Good until', sheet.data.header.good_thru],
                      ['Terms', sheet.data.header.terms],
                    ] as const
                  ).map(([k, v]) => (
                    <div key={k} className="contents">
                      <dt className="text-muted-foreground">{k}</dt>
                      <dd>{v || '–'}</dd>
                    </div>
                  ))}
                </dl>
                <table className="w-full text-xs">
                  <thead className="text-left text-muted-foreground">
                    <tr>
                      <th className="py-1 pr-2 font-medium">#</th>
                      <th className="py-1 pr-2 font-medium">Description</th>
                      <th className="py-1 pr-2 text-right font-medium">Qty</th>
                      <th className="py-1 pr-2 text-right font-medium">Unit price</th>
                      <th className="py-1 text-right font-medium">Amount</th>
                    </tr>
                  </thead>
                  <tbody>
                    {sheet.data.lines.map((l) => (
                      <tr key={l.item} className="border-t">
                        <td className="py-1 pr-2">{l.item}</td>
                        <td className="py-1 pr-2">{l.description}</td>
                        <td className="py-1 pr-2 text-right tabular-nums">{l.quantity}</td>
                        <td className="py-1 pr-2 text-right tabular-nums">{money(l.unit_price, 'USD')}</td>
                        <td className="py-1 text-right tabular-nums">{money(l.amount, 'USD')}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                <p className="text-right font-medium tabular-nums">Total {money(sheet.data.total, 'USD')}</p>
                {sheet.data.reminder && <p className="text-xs text-muted-foreground">{sheet.data.reminder}</p>}
                {sheet.data.paste_ready === false && (
                  <div className="rounded-md bg-warn-soft px-3 py-2 text-xs text-warn" role="status">
                    <p className="font-medium">
                      {(sheet.data.unmapped_items ?? []).length || 'Some'} item
                      {(sheet.data.unmapped_items ?? []).length === 1 ? ' needs' : 's need'} a Sage id before this can be pasted.
                    </p>
                    <ul className="mt-1 grid gap-0.5">
                      {(sheet.data.unmapped_items ?? []).map((u, i) => (
                        <li key={i}>
                          Item {u.item}: {u.description ?? u.item_id ?? ''}
                          {u.reason ? ` (${u.reason})` : ''}
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
              </div>
            )}
            <DialogFooter>
              <Button
                variant="outline"
                disabled={sheet.data?.paste_ready === false}
                onClick={() =>
                  void downloadBlob(`${BASE}/${id}/sage-quote.xlsx`, `sage-quote-${id}.xlsx`).catch((e: Error) =>
                    toast.error('It could not be downloaded', { description: e.message }),
                  )
                }
              >
                <Download /> Paste-ready sheet (Excel)
              </Button>
              <Button onClick={() => setSage(false)}>
                <T>Close</T>
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      )}
    </>
  );
}

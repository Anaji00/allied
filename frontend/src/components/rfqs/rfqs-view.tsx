'use client';

import { InlineCell, saveRecordField } from '@/components/data/inline-cell';
import Link from 'next/link';
import { useState } from 'react';
import { parseAsBoolean, parseAsInteger, parseAsStringLiteral, useQueryState } from 'nuqs';
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import { Loader2, Plus } from 'lucide-react';
import { DataTable, columnHelper, recordKey } from '@/components/data/data-table';
import { DetailPanel, Facts } from '@/components/data/detail-panel';
import { OwnerField } from '@/components/organize/owner-field';
import { Tags } from '@/components/organize/tags';
import { PasteToFill } from '@/components/extract/paste-to-fill';
import { OpenJob } from '@/components/jobs/open-job';
import { CompareForOrder } from '@/components/jobs/compare-for-order';
import { RecordFields } from '@/components/data/record-fields';
import { UpdatesPanel } from '@/components/data/updates-panel';
import { CommentCount, useCommentCounts } from '@/components/data/updates-panel';
import { SavedViews } from '@/components/data/saved-views';
import { DownloadMenu } from '@/components/data/download-menu';
import { Field, FilterChips, NativeSelect, PanelHeading } from '@/components/data/filters';
import { EmptyState, ErrorState, RowsSkeleton } from '@/components/data/states';
import { ToneBadge, type Tone } from '@/components/data/tone-badge';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Kbd } from '@/components/ui/kbd';
import { Textarea } from '@/components/ui/textarea';
import { useAuth } from '@/context/AuthContext';
import { useMediaQuery } from '@/hooks/use-media-query';
import { useListNav } from '@/hooks/use-list-nav';
import { authFetch } from '@/lib/api';
import { dateTime, money, person, words } from '@/lib/format';
import { addRfq, fetchRfqs, updateRfq } from '@/lib/opsApi';
import { BulkBar } from '@/components/data/bulk-bar';
import { PersonSelect, SuggestInput, useAppPeople, useKnownCustomers } from '@/components/data/pick';
import { useSuppliers } from '@/components/orders/use-orders';
import { RowActions } from '@/components/data/row-actions';
import { cn } from '@/lib/utils';

type Rfq = {
  id: number;
  number: string;
  customer?: string | null;
  contact_email?: string | null;
  subject?: string | null;
  summary?: string | null;
  items?: { quantity?: number | string; unit?: string; description?: string }[];
  complexity: string;
  status: string;
  state: string;
  reasons?: string[];
  owner_email?: string | null;
  vendor?: string | null;
  received_at?: string | null;
  acknowledged_at?: string | null;
  effective_due_at?: string | null;
  hours_left?: number | null;
  age_business_days?: number;
  paused_hours?: number | null;
  quote_number?: string | null;
  quote_amount?: number | null;
  close_reason?: string | null;
  history?: { at: string; change: string; by: string }[];
};
type Page = {
  rfqs: Rfq[];
  metrics?: {
    open?: number;
    overdue?: number;
    turnaround_median_days?: number | null;
    on_time_pct?: number | null;
    win_rate?: number | null;
    win_rate_by_speed?: Record<string, number | null>;
    open_by_age?: Record<string, number>;
  };
  targets?: { ack_hours: number; simple_days: number; standard_days: number; complex_days: number };
};

const STATUS_LABEL: Record<string, string> = {
  NEW: 'New, not acknowledged',
  ACKNOWLEDGED: 'Acknowledged',
  CLARIFYING: 'Waiting on customer',
  WAITING_VENDOR: 'Waiting on vendor price',
  PRICING: 'Pricing',
  QUOTE_SENT: 'Quote sent',
  WON: 'Won',
  LOST: 'Lost',
  NO_BID: 'Not quoted',
};
export const STATE: Record<string, { label: string; tone: Tone }> = {
  overdue: { label: 'Overdue', tone: 'bad' },
  ack_overdue: { label: 'Not acknowledged', tone: 'bad' },
  due_soon: { label: 'Due soon', tone: 'warn' },
  chase_vendor: { label: 'Follow up with vendor', tone: 'warn' },
  paused: { label: 'Clock paused', tone: 'info' },
  open: { label: 'On time', tone: 'ok' },
  quoted: { label: 'Quoted', tone: 'info' },
  closed: { label: 'Closed', tone: 'neutral' },
};
const NEXT = ['ACKNOWLEDGED', 'CLARIFYING', 'WAITING_VENDOR', 'PRICING', 'QUOTE_SENT', 'WON', 'LOST', 'NO_BID'];
const CLOSED = ['WON', 'LOST', 'NO_BID'];
const pct = (v?: number | null) => (v == null ? '–' : `${Math.round(v * 100)}%`);
// Working hours as a person says them: whole working days (8 hours) once it is a day or more.
const workTime = (h: number) =>
  h >= 8
    ? `${Math.round(h / 8)} working day${Math.round(h / 8) === 1 ? '' : 's'}`
    : `${Math.round(h)} working hour${Math.round(h) === 1 ? '' : 's'}`;
const hoursLeft = (r: Rfq) =>
  r.hours_left == null ? '' : r.hours_left <= 0 ? `${workTime(Math.abs(r.hours_left))} late` : `${workTime(r.hours_left)} left`;

const SHOW = ['open', 'mine', 'all'] as const;
const col = columnHelper<Rfq>();

/** Who looks after a quote request, changed where it sits. Type a name or email; the server finds the person and says if it cannot. */
function OwnerCell({ rfq, shown }: { rfq: Rfq; shown: string }) {
  const client = useQueryClient();
  const { hasRole } = useAuth();
  if (!hasRole('OPERATOR')) return <>{shown}</>;
  return (
    <InlineCell
      label="who looks after this quote request"
      value={rfq.owner_email ?? ''}
      shown={shown}
      save={async (text) => {
        await saveRecordField('rfq', rfq.number, 'owner_email', text);
        void client.invalidateQueries({ queryKey: ['rfqs'] });
      }}
    />
  );
}

export function RfqsView() {
  useAppPeople(); // warm the people list so the Log an RFQ dialog opens with it ready
  const { hasRole, employeeEmail } = useAuth();
  const canEdit = hasRole('OPERATOR');
  const wide = useMediaQuery('(min-width: 1280px)');
  const [show, setShow] = useQueryState('show', parseAsStringLiteral(SHOW).withDefault('open'));
  // `id` is the link alerts and autopilot already use.
  const [id, setId] = useQueryState('id', parseAsInteger);
  const [adding, setAdding] = useState(false);
  // "+ New" lands here with ?new=true: open the form once, then clear the flag.
  const [wantsNew, setWantsNew] = useQueryState('new', parseAsBoolean);
  const { data, isPending, isFetching, error, refetch } = useQuery({
    queryKey: ['rfqs', show],
    queryFn: async () => (await fetchRfqs(show !== 'all', show === 'mine')) as Page,
    placeholderData: keepPreviousData,
  });

  const rows = data?.rfqs ?? [];
  const index = rows.findIndex((r) => r.id === id);
  const selected = rows[index];
  const open = (r?: Rfq) => void setId(r ? r.id : null);
  useListNav(rows, index, open);
  const m = data?.metrics;
  const t = data?.targets;

  const client = useQueryClient();
  // A new request just needs someone to say "got it"; that is the one step worth a button on the row.
  const acknowledge = useMutation({
    mutationFn: (r: Rfq) => updateRfq(r.id, { status: 'ACKNOWLEDGED' }),
    onSuccess: () => toast.success('Marked as received'),
    onError: (e) => toast.error('Couldn’t update it', { description: e.message }),
    onSettled: () => client.invalidateQueries({ queryKey: ['rfqs'] }),
  });

  const [ticked, setTicked] = useState<Set<string>>(() => new Set());
  // Only rows still on screen count: a filter change or refresh can drop ticked rows.
  const tickedRows = rows.filter((r) => ticked.has(String(r.id)));
  const gotItMany = useMutation({
    mutationFn: async (list: Rfq[]) => {
      const failed: string[] = [];
      for (const r of list) {
        try {
          await updateRfq(r.id, { status: 'ACKNOWLEDGED' });
        } catch {
          failed.push(r.number);
        }
      }
      return { done: list.length - failed.length, failed };
    },
    onSuccess: (r) => {
      setTicked(new Set());
      if (r.done) toast.success(`${r.done} marked as received`);
      if (r.failed.length) toast.error(`${r.failed.length} didn’t update`, { description: r.failed.join(', ') });
    },
    onSettled: () => client.invalidateQueries({ queryKey: ['rfqs'] }),
  });

  const comments = useCommentCounts(
    'rfq',
    rows.map((r) => String(r.id)),
  ).data;
  const columns = col.columns([
    col.accessor('number', {
      header: 'RFQ',
      cell: (c) => (
        <span className="whitespace-nowrap">
          <span className="font-mono text-xs">{c.getValue()}</span>
          <CommentCount n={comments?.[String(c.row.original.id)]} />
        </span>
      ),
    }),
    col.accessor('customer', { header: 'Customer', meta: { className: 'max-w-28 truncate' }, cell: (c) => c.getValue() || 'Unknown' }),
    col.accessor('subject', { header: 'What to quote', meta: { className: 'max-w-40 truncate' }, cell: (c) => c.getValue() || '–' }),
    col.accessor('status', { header: 'Status', meta: { hideBelow: 'xl' }, cell: (c) => STATUS_LABEL[c.getValue()] ?? words(c.getValue()) }),
    col.accessor('effective_due_at', {
      header: 'Quote due',
      cell: (c) => (
        <span className="grid">
          <span className="whitespace-nowrap">{dateTime(c.getValue())}</span>
          {hoursLeft(c.row.original) && <span className="text-xs text-muted-foreground">{hoursLeft(c.row.original)}</span>}
        </span>
      ),
    }),
    col.accessor('state', {
      header: 'State',
      cell: (c) => {
        const s = STATE[c.getValue()] ?? { label: c.getValue(), tone: 'neutral' as Tone };
        return <ToneBadge tone={s.tone}>{s.label}</ToneBadge>;
      },
    }),
    col.accessor('owner_email', {
      header: 'Owner',
      meta: { hideBelow: '2xl' },
      cell: (c) => <OwnerCell rfq={c.row.original} shown={person(c.getValue(), employeeEmail) || '–'} />,
    }),
    col.display({
      id: 'next',
      header: () => <span className="sr-only">Next step</span>,
      meta: { align: 'right' },
      cell: (c) => {
        const r = c.row.original;
        return (
          <RowActions
            rowLabel={r.number}
            main={
              canEdit && r.status === 'NEW'
                ? {
                    label: 'Confirm receipt',
                    busy: acknowledge.isPending && acknowledge.variables?.id === r.id,
                    onClick: () => acknowledge.mutate(r),
                  }
                : null
            }
          />
        );
      },
    }),
  ]);

  return (
    <div className="grid gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <FilterChips
          label="Show"
          value={show}
          onChange={(v) => {
            void setShow(v === 'open' ? null : v);
            open(undefined);
          }}
          options={[
            { value: 'open', label: 'Open', count: m?.open },
            { value: 'mine', label: 'Mine' },
            { value: 'all', label: 'All, incl. closed' },
          ]}
        />
        <div className="ml-auto flex items-center gap-1">
          <SavedViews screen="rfqs" />
          {hasRole('OPERATOR') && <DownloadMenu list="rfqs" />}
          {canEdit && (
            <Button size="sm" className="ml-1" onClick={() => setAdding(true)}>
              <Plus /> Log an RFQ
            </Button>
          )}
        </div>
      </div>
      {m && (
        <dl className="grid grid-cols-2 gap-2 sm:grid-cols-5">
          {[
            ['Overdue', String(m.overdue ?? 0), Boolean(m.overdue)],
            ['Median time to quote', m.turnaround_median_days != null ? `${m.turnaround_median_days} d` : 'Not enough yet', false],
            ['Quoted on time', m.on_time_pct == null ? 'Not enough yet' : pct(m.on_time_pct), false],
            ['Win rate', m.win_rate == null ? 'Not enough yet' : pct(m.win_rate), false],
            [
              'Open by age',
              ['0-1 days', '2-3 days', '4-5 days', 'over 5 days']
                .map((b) => `${b.replace(' days', 'd').replace('over 5 d', '5d+').replace('over 5d', '5d+')} ${m.open_by_age?.[b] ?? 0}`)
                .join(' · '),
              false,
            ],
          ].map(([label, value, bad]) => (
            <div key={String(label)} className="grid gap-0.5 rounded-lg border bg-card px-3 py-2">
              <dt className="text-xs text-muted-foreground">{label}</dt>
              <dd className={cn('text-base font-semibold tabular-nums', bad && 'text-bad')}>{value}</dd>
            </div>
          ))}
        </dl>
      )}
      {t && (
        <details className="text-xs text-muted-foreground">
          <summary className="w-fit cursor-pointer hover:text-foreground">How these numbers are counted</summary>
          <p className="mt-1.5 max-w-3xl">
            Acknowledge within {t.ack_hours} working hours. Quote within {t.simple_days} day for a repeat part, {t.standard_days} days
            standard, or {t.complex_days} days for a new design or vendor pricing.
            {m?.win_rate_by_speed &&
              ` Win rate when quoted within 2 days: ${pct(m.win_rate_by_speed['within 2 days'])}; slower: ${pct(m.win_rate_by_speed.slower)}.`}{' '}
            Open by age counts business days: 0-1 / 2-3 / 4-5 / over 5.
          </p>
        </details>
      )}

      <div className={cn('grid items-start gap-4', wide && selected && 'grid-cols-[minmax(0,1fr)_26rem]')}>
        <div className={cn('grid min-w-0 gap-2 transition-opacity', isFetching && !isPending && 'opacity-70')}>
          {isPending ? (
            <RowsSkeleton rows={8} />
          ) : error ? (
            <ErrorState error={error} onRetry={() => void refetch()} />
          ) : (
            <>
              <BulkBar
                count={tickedRows.length}
                noun="request"
                actionLabel="Confirm receipt"
                busy={gotItMany.isPending}
                onAction={() => gotItMany.mutate(tickedRows)}
                onClear={() => setTicked(new Set())}
              />
              <DataTable
                label="Requests for quote"
                columns={columns}
                data={rows}
                getRowId={(r) => String(r.id)}
                checked={ticked}
                onCheckedChange={setTicked}
                canCheck={(r) => canEdit && r.status === 'NEW'}
                recordName={(r) => recordKey('rfq', r.id)}
                selectedId={id != null ? String(id) : null}
                onSelect={open}
                minWidth={900}
                empty={
                  <EmptyState
                    title="No RFQs here"
                    action={
                      <Link href="/orders?tab=rfqs&new=true" className="rounded-md border px-3 py-1.5 text-sm font-medium hover:bg-muted">
                        Log a quote request
                      </Link>
                    }
                  >
                    Quote requests that arrive by email are logged automatically. You can also log one by hand.
                  </EmptyState>
                }
              />
            </>
          )}
          {rows.length > 0 && (
            <p className="hidden text-xs text-muted-foreground md:block">
              <Kbd>J</Kbd>
              <Kbd>K</Kbd> move · <Kbd>Esc</Kbd> close
            </p>
          )}
          {id != null && data && !selected && (
            <p role="status" className="text-sm text-warn">
              That RFQ isn’t in this list{show === 'all' ? '' : '; it may be closed (choose All)'}.
            </p>
          )}
        </div>
        <DetailPanel
          open={Boolean(selected)}
          onClose={() => open(undefined)}
          recordName={selected ? recordKey('rfq', selected.id) : undefined}
          title={selected ? <span className="font-mono">{selected.number}</span> : ''}
          description={selected?.customer ?? undefined}
        >
          {selected && <RfqDetail key={`${selected.id}-${selected.history?.length}`} rfq={selected} canEdit={canEdit} />}
        </DetailPanel>
      </div>
      {canEdit && (
        <AddRfq
          open={adding || Boolean(wantsNew)}
          onOpenChange={(o) => {
            setAdding(o);
            if (!o) void setWantsNew(null);
          }}
          onAdded={(rid) => {
            void setShow(null);
            void setId(rid);
          }}
        />
      )}
    </div>
  );
}

function RfqDetail({ rfq: r, canEdit }: { rfq: Rfq; canEdit: boolean }) {
  const client = useQueryClient();
  const { employeeEmail } = useAuth();
  const blank = { status: '', reason: '', owner_email: '', vendor: '', quote_number: '', quote_amount: '', note: '' };
  const [form, setForm] = useState(blank);
  const suppliers = useSuppliers();
  const set = (k: keyof typeof blank) => (e: { target: { value: string } }) => setForm({ ...form, [k]: e.target.value });
  const changes = Object.fromEntries(Object.entries(form).filter(([, v]) => v.trim()));
  const needsReason = ['LOST', 'NO_BID'].includes(form.status);
  const save = useMutation({
    mutationFn: () => updateRfq(r.id, changes),
    onSuccess: () => {
      toast.success('Saved');
      setForm(blank);
      void client.invalidateQueries({ queryKey: ['rfqs'] });
    },
    onError: (e) => toast.error('Not saved', { description: e.message }),
  });
  const [comparing, setComparing] = useState(false);
  const st = STATE[r.state] ?? { label: words(r.state), tone: 'neutral' as Tone };

  return (
    <div className="grid gap-4">
      <OpenJob rfqId={r.id} />
      <OwnerField kind="rfq" refId={r.number} />
      <Tags kind="rfq" refId={r.number} />
      <Button variant="outline" size="sm" className="justify-self-start" onClick={() => setComparing(true)}>
        Compare drawings
      </Button>
      {comparing && (
        <CompareForOrder orderRef={r.number} jobRef={(r as { job_ref?: string | null }).job_ref} onClose={() => setComparing(false)} />
      )}
      <RecordFields kind="rfq" refId={r.number} title="Details (click to change)" />
      <div className="flex flex-wrap gap-1.5">
        <ToneBadge tone={st.tone}>{st.label}</ToneBadge>
        {(r.reasons ?? []).map((x) => (
          <ToneBadge key={x} tone={st.tone === 'ok' ? 'neutral' : st.tone}>
            {x}
          </ToneBadge>
        ))}
      </div>
      {r.subject && <p className="text-sm font-medium">{r.subject}</p>}
      {r.summary && <p className="text-[13px] whitespace-pre-wrap text-muted-foreground">{r.summary}</p>}
      {(r.items?.length ?? 0) > 0 && (
        <ul className="grid list-disc gap-0.5 pl-5 text-[13px]">
          {r.items!.map((i, n) => (
            <li key={n}>
              {i.quantity} {i.unit} {i.description}
            </li>
          ))}
        </ul>
      )}
      <Facts
        items={[
          ['Status', STATUS_LABEL[r.status] ?? words(r.status)],
          ['Contact', r.contact_email || '–'],
          ['Owner', person(r.owner_email, employeeEmail) || '–'],
          ['Kind', words(r.complexity)],
          ['Received', dateTime(r.received_at)],
          ['Acknowledged', r.acknowledged_at ? dateTime(r.acknowledged_at) : 'Not yet'],
          ['Quote due', `${dateTime(r.effective_due_at)}${hoursLeft(r) ? ` (${hoursLeft(r)})` : ''}`],
          ['Vendor asked', r.vendor || '–'],
          ['Quote', [r.quote_number, r.quote_amount != null ? money(r.quote_amount) : null].filter(Boolean).join(' · ') || '–'],
          ['Age', `${r.age_business_days ?? 0} business days`],
          ...(r.paused_hours ? ([['Paused (waiting on customer)', `${r.paused_hours.toFixed(1)} working h`]] as [string, string][]) : []),
          ...(r.close_reason ? ([['Closed', `${STATUS_LABEL[r.status] ?? r.status}: ${r.close_reason}`]] as [string, string][]) : []),
        ]}
      />

      {canEdit && (
        <form
          className="grid gap-3 rounded-md border p-3"
          onSubmit={(e) => {
            e.preventDefault();
            if (form.status === 'QUOTE_SENT' && !form.quote_number.trim() && !form.quote_amount.trim()) {
              toast.error('Give the quote number or amount when marking it sent.');
              return;
            }
            if (Object.keys(changes).length && (!needsReason || form.reason.trim())) save.mutate();
          }}
        >
          <PanelHeading>{CLOSED.includes(r.status) ? 'Reopen or update' : 'Move it along'}</PanelHeading>
          <Field label="Status">
            <NativeSelect value={form.status} onChange={set('status')}>
              <option value="">Keep: {STATUS_LABEL[r.status] ?? r.status}</option>
              {NEXT.filter((s) => s !== r.status).map((s) => (
                <option key={s} value={s}>
                  {STATUS_LABEL[s]}
                </option>
              ))}
            </NativeSelect>
          </Field>
          {needsReason && (
            <Field label="Why?" hint="Price, lead time, spec, no response… The win-rate report learns from this.">
              <Input value={form.reason} onChange={set('reason')} required />
            </Field>
          )}
          {form.status === 'WAITING_VENDOR' && (
            <Field label="Vendor asked for a price">
              <SuggestInput
                value={form.vendor}
                onChange={(v) => setForm({ ...form, vendor: v })}
                options={(suppliers.data ?? []).map((s) => s.name)}
              />
            </Field>
          )}
          <div className="grid grid-cols-2 gap-3">
            <Field label="Quote number">
              <Input value={form.quote_number} onChange={set('quote_number')} />
            </Field>
            <Field label="Quote total (USD)">
              <Input inputMode="decimal" value={form.quote_amount} onChange={set('quote_amount')} />
            </Field>
          </div>
          <Field label="Owner">
            <PersonSelect
              value={form.owner_email}
              onChange={(v) => setForm({ ...form, owner_email: v })}
              none={r.owner_email ? 'Keep the current owner' : 'Nobody yet'}
            />
          </Field>
          <Field label="Note">
            <Textarea rows={2} value={form.note} onChange={set('note')} />
          </Field>
          <Button
            type="submit"
            size="sm"
            className="justify-self-start"
            disabled={!Object.keys(changes).length || (needsReason && !form.reason.trim()) || save.isPending}
          >
            {save.isPending && <Loader2 className="animate-spin" />}
            Save
          </Button>
        </form>
      )}

      <UpdatesPanel itemType="rfq" itemRef={String(r.id)} />

      {(r.history?.length ?? 0) > 0 && (
        <div className="grid gap-2">
          <PanelHeading>History</PanelHeading>
          <ol className="grid gap-3 border-l pl-4">
            {[...(r.history ?? [])].reverse().map((h, i) => (
              <li key={`${h.at}-${i}`} className="relative grid gap-0.5 text-[13px]">
                <span className="absolute top-1.5 -left-[21px] size-2 rounded-full bg-muted-foreground/60" aria-hidden />
                <span className="font-medium">{h.change}</span>
                <span className="text-xs text-muted-foreground">
                  {dateTime(h.at)} · {h.by}
                </span>
              </li>
            ))}
          </ol>
        </div>
      )}
    </div>
  );
}

function AddRfq({ open, onOpenChange, onAdded }: { open: boolean; onOpenChange: (open: boolean) => void; onAdded: (id: number) => void }) {
  const client = useQueryClient();
  const blank = { customer: '', contact_email: '', subject: '', summary: '', complexity: 'STANDARD', owner_email: '' };
  const customers = useKnownCustomers();
  const [form, setForm] = useState(blank);
  const [pasting, setPasting] = useState(false);
  // What the app read from a pasted email, so the person's corrections can be counted after saving.
  const [extraction, setExtraction] = useState<{ id: string; shown: Record<string, string> } | null>(null);
  const set = (k: keyof typeof blank) => (e: { target: { value: string } }) => setForm({ ...form, [k]: e.target.value });
  const add = useMutation({
    mutationFn: async () =>
      (await addRfq({ ...form, owner_email: form.owner_email || null, contact_email: form.contact_email || null })) as Rfq,
    onSuccess: (r) => {
      toast.success(`Logged ${r.number}`);
      if (extraction)
        void authFetch('/api/v1/extract/feedback', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            extraction_id: extraction.id,
            fields: {
              customer: form.customer,
              contact_email: form.contact_email,
              subject: form.subject,
              items: form.summary,
            },
          }),
        }).catch(() => null);
      setExtraction(null);
      void client.invalidateQueries({ queryKey: ['rfqs'] });
      setForm(blank);
      onOpenChange(false);
      onAdded(r.id);
    },
    onError: (e) => toast.error('The RFQ wasn’t logged', { description: e.message }),
  });
  const ready = form.customer.trim() || form.subject.trim();

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[90svh] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Log an RFQ</DialogTitle>
          <DialogDescription>For requests that came by phone or in person. Emailed ones are logged automatically.</DialogDescription>
        </DialogHeader>
        <Button type="button" variant="outline" size="sm" className="justify-self-start" onClick={() => setPasting(true)}>
          Paste an email to fill this in
        </Button>
        {pasting && (
          <PasteToFill
            kind="rfq-from-email"
            labels={{
              customer: 'Customer',
              contact_email: 'Contact email',
              subject: 'What to quote',
              items: 'Lines (quantity and what)',
              customer_rfq_number: 'Customer’s RFQ number',
              due_date: 'Due date',
            }}
            onClose={() => setPasting(false)}
            onUse={(v, id) => {
              const details = [
                v.items,
                v.customer_rfq_number ? `Customer RFQ: ${v.customer_rfq_number}` : '',
                v.due_date ? `Due: ${v.due_date}` : '',
              ]
                .filter(Boolean)
                .join('\n');
              setForm((f) => ({
                ...f,
                customer: v.customer ?? f.customer,
                contact_email: v.contact_email ?? f.contact_email,
                subject: v.subject ?? f.subject,
                summary: details || f.summary,
              }));
              if (id) setExtraction({ id, shown: v });
            }}
          />
        )}
        <form
          id="add-rfq"
          className="grid gap-3"
          onSubmit={(e) => {
            e.preventDefault();
            if (ready) add.mutate();
          }}
        >
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Customer">
              <SuggestInput
                value={form.customer}
                onChange={(v) => setForm({ ...form, customer: v })}
                options={customers.data ?? []}
                placeholder="e.g. Owens Corning Edmonton"
              />
            </Field>
            <Field label="Contact email">
              <Input type="email" value={form.contact_email} onChange={set('contact_email')} />
            </Field>
          </div>
          <Field label="What to quote">
            <Input value={form.subject} onChange={set('subject')} />
          </Field>
          <Field label="Details">
            <Textarea rows={3} value={form.summary} onChange={set('summary')} />
          </Field>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Kind of quote" hint="Sets the deadline.">
              <NativeSelect value={form.complexity} onChange={set('complexity')}>
                <option value="SIMPLE">Repeat or catalogue part (1 day)</option>
                <option value="STANDARD">Standard (2 days)</option>
                <option value="COMPLEX">New design or vendor pricing (5 days)</option>
              </NativeSelect>
            </Field>
            <Field label="Owner">
              <PersonSelect value={form.owner_email} onChange={(v) => setForm({ ...form, owner_email: v })} none="Who will quote it" />
            </Field>
          </div>
        </form>
        <DialogFooter>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button type="submit" form="add-rfq" disabled={!ready || add.isPending}>
            {add.isPending && <Loader2 className="animate-spin" />}
            Log RFQ
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

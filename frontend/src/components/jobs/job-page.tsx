'use client';

import { Fragment } from 'react';
import { JobChecklist } from './job-checklist';
import { MarkSentButton, SendPoButton } from './po-send';
import { useLocalFlag } from '@/hooks/use-local-flag';
import { CompanyLink } from '@/components/data/company-link';
import { ask } from '@/lib/ask';
import { rememberRecent } from '@/lib/recent';
import { markStep } from '@/lib/firstday';
import { authFetch } from '@/lib/api';
import { useEffect, useState } from 'react';
import Link from 'next/link';
import { useParams, useSearchParams } from 'next/navigation';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import { ArrowLeft, Check, Loader2 } from 'lucide-react';
import { PanelHeading, SectionTabs } from '@/components/data/filters';
import { EmptyState, ErrorState, RowsSkeleton } from '@/components/data/states';
import { ToneBadge, type Tone } from '@/components/data/tone-badge';
import { FileChip } from '@/components/data/item-files';
import { UpdatesPanel } from '@/components/data/updates-panel';
import { Button } from '@/components/ui/button';
import { useAuth } from '@/context/AuthContext';
import { dateTime, day, since, words } from '@/lib/format';
import { cn } from '@/lib/utils';
import { ActionBar } from '@/components/data/action-bar';
import { RecordFields } from '@/components/data/record-fields';
import { SinceStrip } from '@/components/data/since-strip';
import { CompareJobFiles } from './compare-job-files';
import { CallNote } from './call-note';
import { GoTo } from '@/components/data/go-to';
import { Tags } from '@/components/organize/tags';
import { GatesCard, PaymentsCard } from './gates-payments';
import { RedactionPanel } from './redaction-panel';
import { AutomationLog } from './automation-log';
import { PacketRead } from './packet-read';
import { PrepDialog } from './prep-dialog';
import { STAGES, downloadBlob, isStale, jobsCall, stageLabel, type Job } from './job-types';
import { AddJobShipment } from './add-shipment';
import { JobPacket } from './job-packet';
import { VendorQuoteButton } from './vendor-quote';
import { PurchaseOrders } from './po-card';
import { QuoteSheetCard } from './quote-sheet';
import { OrderJourney } from './order-journey';
import { SoInfoSheetButton } from './so-info-sheet';
import { ThreadSummary } from './thread-summary';
import { AskVendorsForPrice } from './ask-vendors';
import { JobStory } from './job-story';
import { SeenBefore } from './seen-before';
import { ResearchCard, SalesOrderCard } from './sales-research';

const PO_STATUS: Record<string, { label: string; tone: Tone }> = {
  DRAFT: { label: 'Draft', tone: 'neutral' },
  APPROVED: { label: 'Approved', tone: 'info' },
  SENT: { label: 'Sent to the vendor', tone: 'ok' },
  ACKNOWLEDGED: { label: 'Vendor confirmed', tone: 'ok' },
};
const PATH_LABEL: Record<string, string> = {
  US_OFFICE_PARCEL: 'US parcel',
  US_MOUNTAIN_MOVERS: 'US drop-ship',
  CN_FREIGHT_FORWARDER: 'China freight',
};
const text = (v: unknown) => (typeof v === 'string' || typeof v === 'number' ? String(v) : '');
const pick = (r: Record<string, unknown>, keys: string[]) => keys.map((k) => text(r[k])).find(Boolean) ?? '';

function Card({ title, children, empty }: { title: string; children?: React.ReactNode; empty?: string }) {
  return (
    <section
      className={
        children == null
          ? 'flex flex-wrap items-baseline gap-x-3 gap-y-1 rounded-lg border bg-card px-4 py-2.5'
          : 'grid content-start gap-2 rounded-lg border bg-card p-4'
      }
    >
      <PanelHeading>{title}</PanelHeading>
      {children ?? <p className="text-sm text-muted-foreground">{empty}</p>}
    </section>
  );
}

const PHASES: [string, number, number][] = [
  ['Quote', 0, 5],
  ['Order', 6, 8],
  ['Shipped', 9, 9],
  ['Closed', 10, 10],
];

/** An approved purchase order that has not really gone to the vendor yet. The job must not read as if the vendor has it. */
function poWaiting(job: Job) {
  const pos = job.purchase_orders ?? [];
  return pos.some((p) => p.status === 'APPROVED') && !pos.some((p) => p.status === 'SENT' || p.status === 'ACKNOWLEDGED');
}

/** Four phases first, with the step the job is on named; one tap shows all eleven steps. */
function StageBar({ job }: { job: Job }) {
  const [all, setAll] = useLocalFlag('allied.job.allSteps');
  const at = Math.max(
    0,
    STAGES.findIndex(([k]) => k === job.stage),
  );
  return (
    <div className="grid gap-2">
      <ol className="grid grid-cols-4 gap-1.5" aria-label="Phases of the job">
        {PHASES.map(([label, from, to]) => {
          const done = at > to;
          const current = at >= from && at <= to;
          return (
            <li
              key={label}
              aria-current={current ? 'step' : undefined}
              className={cn(
                'grid rounded-lg border px-2.5 py-2 text-xs',
                done && 'border-transparent bg-ok-soft text-ok',
                current && 'border-foreground font-medium text-foreground shadow-sm',
                !done && !current && 'text-muted-foreground',
              )}
            >
              <span>
                {done ? '✓ ' : ''}
                {label}
              </span>
              {current && (
                <span className="text-xs font-normal text-muted-foreground">
                  {job.stage === 'PO_ISSUED' && poWaiting(job) ? 'Waiting to send the purchase order' : stageLabel(job.stage)}
                </span>
              )}
            </li>
          );
        })}
      </ol>
      <button
        type="button"
        aria-expanded={all}
        onClick={() => setAll(!all)}
        className="justify-self-start text-xs text-muted-foreground underline underline-offset-2 hover:text-foreground"
      >
        {all ? 'Hide the steps' : 'Show every step'}
      </button>
      {all && <StageSteps job={job} />}
    </div>
  );
}

/** Every step, left to right: finished steps are filled, the current one is marked. */
function StageSteps({ job }: { job: Job }) {
  const done = new Set(job.done ?? []);
  const at = STAGES.findIndex(([k]) => k === job.stage);
  const history = new Map((job.stages ?? []).map((s) => [s.stage, s]));
  return (
    <ol className="flex gap-1.5 overflow-x-auto sm:grid sm:grid-cols-4 lg:grid-cols-6" aria-label="Stages of the job">
      {STAGES.map(([key, label], i) => {
        const current = job.stage === key;
        const finished = done.has(key);
        // A step the job moved past without it being recorded: shown dashed, not as unfinished work.
        const info = history.get(key);
        const unsent = key === 'PO_ISSUED' && poWaiting(job);
        const skipped = info?.skipped || (!finished && !current && at > i && !info?.done);
        return (
          <li
            key={key}
            aria-current={current ? 'step' : undefined}
            className={cn(
              'flex shrink-0 items-center gap-1.5 rounded-lg border px-2.5 py-2 text-xs max-sm:min-w-36 sm:shrink',
              (finished || info?.done) && !unsent && 'border-transparent bg-ok-soft text-ok',
              unsent && 'border-warn text-warn',
              info?.blocked_reason && 'border-warn',
              current && 'border-foreground bg-card font-medium text-foreground shadow-sm',
              !finished && !current && 'text-muted-foreground',
              skipped && 'border-dashed',
            )}
          >
            {(finished || info?.done) && !unsent ? (
              <Check className="size-3.5 shrink-0" aria-hidden="true" />
            ) : (
              <span className={cn('size-2 shrink-0 rounded-full', current ? 'bg-foreground' : 'bg-border')} aria-hidden="true" />
            )}
            <span className="grid min-w-0">
              <span>{unsent ? 'Approved: waiting to send' : label}</span>
              {info?.entered_at && <span className="text-xs font-normal text-muted-foreground">{day(info.entered_at)}</span>}
              {info?.blocked_reason && <span className="text-xs font-normal text-warn">{info.blocked_reason}</span>}
            </span>
            {skipped && <span className="text-xs font-normal">(skipped)</span>}
          </li>
        );
      })}
    </ol>
  );
}

/** One job from the customer's request to the shipment: what is done, what is waiting on whom, the design, the orders and the drafts. */
export function JobPage() {
  const { ref } = useParams<{ ref: string }>();
  const { hasRole } = useAuth();
  const client = useQueryClient();
  const id = decodeURIComponent(String(ref ?? ''));
  const q = useQuery({ queryKey: ['jobs', id], queryFn: () => jobsCall<Job>(`/${encodeURIComponent(id)}`), retry: false });
  const openedRef = q.data?.ref;
  const openedTitle = q.data?.title;
  useEffect(() => {
    if (openedRef) markStep('job');
    if (openedRef) rememberRecent({ label: openedTitle || openedRef, href: `/jobs/${encodeURIComponent(openedRef)}`, kind: 'Job' });
  }, [openedRef, openedTitle]);
  const approve = useMutation({
    mutationFn: () =>
      jobsCall<Job>(`/${encodeURIComponent(id)}/design/approve`, 'POST', q.data?.version != null ? { version: q.data.version } : undefined),
    onSuccess: () => {
      toast.success('Design approved. Purchase orders for this job can now go out.');
      void client.invalidateQueries({ queryKey: ['jobs'] });
    },
    onError: (e) => {
      if (isStale(e)) void client.invalidateQueries({ queryKey: ['jobs'] });
      toast.error(isStale(e) ? 'Someone changed this job' : 'The design wasn’t approved', {
        description: isStale(e) ? 'It has been reloaded. Look it over and try again.' : e.message,
      });
    },
  });

  const doAction = useMutation({
    mutationFn: async (a: { method: string; path: string; body?: unknown }) => {
      const res = await authFetch(a.path, {
        method: a.method,
        headers: a.body ? { 'Content-Type': 'application/json' } : undefined,
        body: a.body ? JSON.stringify(a.body) : undefined,
      });
      if (!res.ok) {
        const j = (await res.json().catch(() => null)) as { detail?: unknown } | null;
        throw new Error(typeof j?.detail === 'string' ? j.detail : `That didn’t work (${res.status}).`);
      }
    },
    onSuccess: () => {
      toast.success('Done');
      void client.invalidateQueries({ queryKey: ['jobs'] });
    },
    onError: (e) => {
      if (isStale(e)) void client.invalidateQueries({ queryKey: ['jobs'] });
      toast.error(isStale(e) ? 'Someone changed this job' : 'That didn’t work', {
        description: isStale(e) ? 'It has been reloaded. Look it over and try again.' : e.message,
      });
    },
  });
  const [comparing, setComparing] = useState(false);
  const [prepping, setPrepping] = useState(false);
  const [noting, setNoting] = useState(false);
  const [packet, setPacket] = useState(false);
  const [showOverseas, setShowOverseas] = useState(false);
  type Section = 'overview' | 'engineering' | 'purchasing' | 'shipping';
  // A link such as /jobs/<ref>?tab=pricing opens that section; a section the person picks by hand wins until the link changes.
  const tabParam = useSearchParams().get('tab');
  const fromLink = (
    {
      overview: 'overview',
      engineering: 'engineering',
      files: 'engineering',
      purchasing: 'purchasing',
      pricing: 'purchasing',
      costs: 'purchasing',
      shipping: 'shipping',
      docs: 'shipping',
    } as Record<string, Section>
  )[tabParam ?? ''];
  const [picked, setPicked] = useState<{ from: string | null; to: Section } | null>(null);
  const section: Section = picked && picked.from === tabParam ? picked.to : (fromLink ?? 'overview');
  const setSection = (to: Section) => setPicked({ from: tabParam, to });
  // A button inside a card (e.g. "Record the deposit payment") can ask the page to open another section and scroll to a box in it.
  useEffect(() => {
    const open = (e: Event) => {
      const { section: to, target } = (e as CustomEvent<{ section: typeof section; target?: string }>).detail ?? {};
      if (!to) return;
      setPicked({ from: tabParam, to });
      window.setTimeout(() => document.getElementById(target ?? '')?.scrollIntoView({ behavior: 'smooth', block: 'center' }), 150);
    };
    window.addEventListener('allied:job-section', open);
    return () => window.removeEventListener('allied:job-section', open);
  }, [tabParam]);
  if (q.isPending) return <RowsSkeleton rows={6} />;
  if (q.isError) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />;
  const job = q.data;
  if (!job)
    return (
      <EmptyState title="Job not found">
        It may have been removed, or the link is wrong. Go back to the Jobs list and pick it there.
      </EmptyState>
    );

  const pos = job.purchase_orders ?? [];
  const approved = Boolean(job.design?.approved_at);
  /**
   * The first thing to do on this job, as one button. A step the server gives a ready-made action for is done right here; the ones
   * that need a form or a choice take you to the box that has it.
   */
  const nextButton = (step: NonNullable<Job['next_steps']>[number]) => {
    const go = (to: typeof section) => (
      <Button
        size="sm"
        onClick={() => {
          setSection(to);
          window.scrollTo({ top: 0, behavior: 'smooth' });
        }}
      >
        {to === 'purchasing' ? 'Open the purchase orders' : to === 'shipping' ? 'Open shipping' : 'Open it'}
      </Button>
    );
    if (step.locked_reason) return <span className="text-xs text-muted-foreground">{step.locked_reason}</span>;
    // Sending needs a look at the email first, so these two go through their own steps and not the one-press action.
    const poId = /purchase-orders\/(\d+)\//.exec(step.action?.path ?? '')?.[1];
    if (poId && step.key === 'send_po') {
      const vendor = pos.find((p) => String(p.id) === poId)?.vendor ?? 'the vendor';
      return <SendPoButton poId={poId} vendor={vendor} onDone={() => void q.refetch()} />;
    }
    if (poId && step.key === 'mark_po_sent') return <MarkSentButton poId={poId} onDone={() => void q.refetch()} />;
    if (step.action) {
      const a = step.action;
      return (
        <Button
          size="sm"
          disabled={doAction.isPending}
          onClick={async () => {
            if (await ask(`${a.label}?`, { yes: `Yes, ${a.label.toLowerCase()}` })) doAction.mutate(a);
          }}
        >
          {doAction.isPending && <Loader2 className="animate-spin" />} {a.label}
        </Button>
      );
    }
    if (step.key === 'approve_design')
      return hasRole('MANAGER') ? (
        <Button
          size="sm"
          disabled={approve.isPending}
          onClick={async () => {
            if (await ask('Approve this design? Purchase orders for the job can then go to the vendor.', { yes: 'Yes, approve it' }))
              approve.mutate();
          }}
        >
          {approve.isPending && <Loader2 className="animate-spin" />} Approve the design
        </Button>
      ) : (
        <span className="text-xs text-muted-foreground">A manager approves the design.</span>
      );
    if (step.key === 'approve_po' || step.key === 'make_sales_order') return go('purchasing');
    if (step.key === 'ship') return go('shipping');
    return null;
  };
  const drafts = job.drafts ?? [];
  const ships = job.shipments ?? [];
  const shipOptions = ships
    .filter((s) => Number.isFinite(Number(s.id)))
    .map((s) => ({ id: Number(s.id), label: String(pick(s, ['reference', 'container', 'booking', 'tracking']) || `Shipment ${s.id}`) }));
  const isDomestic = job.fulfilment_path === 'US_OFFICE_PARCEL' || job.fulfilment_path === 'US_MOUNTAIN_MOVERS';
  // Asking vendors for a price is for the quote stages; once the customer has ordered it only gets in the way.
  const hasChecklist = (job.checklist?.length ?? 0) > 0;
  const beforeOrder = ['RFQ', 'RESEARCH', 'ENGINEERING', 'DESIGN_APPROVED', 'VENDOR_QUOTE', 'CUSTOMER_QUOTED'].includes(job.stage);
  const showGatesAndPayments = !isDomestic || showOverseas;

  return (
    <div className="grid gap-4">
      <div className="grid gap-1">
        <Link href="/jobs" className="inline-flex w-fit items-center gap-1 text-xs text-muted-foreground hover:text-foreground">
          <ArrowLeft className="size-3" /> All jobs
        </Link>
        <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          <h2 className="text-xl font-semibold tracking-tight">{job.title}</h2>
          <span className="font-mono text-xs text-muted-foreground">{job.ref}</span>
          <ToneBadge tone={job.stage === 'PO_ISSUED' && poWaiting(job) ? 'warn' : 'info'}>
            {job.stage === 'PO_ISSUED'
              ? (job.po_chip ?? (poWaiting(job) ? 'Waiting to send' : stageLabel(job.stage)))
              : stageLabel(job.stage)}
          </ToneBadge>
          {job.fulfilment_path && <ToneBadge tone="neutral">{PATH_LABEL[job.fulfilment_path] ?? words(job.fulfilment_path)}</ToneBadge>}
          {hasRole('OPERATOR') && (
            <span className="ml-auto">
              <SoInfoSheetButton job={job} />
            </span>
          )}
        </div>
        <p className="text-sm text-muted-foreground">
          {job.customer ? <CompanyLink name={job.customer} /> : 'Customer not named'}
          {job.sales_order?.customer_reference || job.customer_reference
            ? ` · their reference ${job.sales_order?.customer_reference || job.customer_reference}`
            : ''}
          {job.updated_at ? ` · updated ${since(job.updated_at)}` : ''}
        </p>
      </div>

      <ActionBar
        server={{ kind: 'job', ref: job.ref }}
        subject={`${job.ref}: ${job.title}`}
        text={[
          `${job.ref}: ${job.title}`,
          job.customer ? `Customer: ${job.customer}` : '',
          job.customer_reference ? `Their reference: ${job.customer_reference}` : '',
          `Stage: ${stageLabel(job.stage)}`,
          ...(job.waiting ?? []).map((w) => `Waiting: ${w.what}${w.who ? ` (${w.who})` : ''}`),
          ...(job.purchase_orders ?? []).map((p) => `PO ${p.po_number} to ${p.vendor}: ${p.status}`),
          `${typeof window === 'undefined' ? '' : window.location.origin}/jobs/${job.ref}`,
        ]
          .filter(Boolean)
          .join('\n')}
        thread={job.thread ? { itemType: job.thread.entity === 'rfq' ? 'rfq' : 'order', itemRef: String(job.thread.id) } : undefined}
        onDownload={
          hasRole('OPERATOR')
            ? () =>
                void downloadBlob(`/api/v1/jobs/${encodeURIComponent(job.ref)}/sheet.pdf`, `${job.ref}.pdf`).catch((e: Error) =>
                  toast.error('Couldn’t make it', { description: e.message }),
                )
            : undefined
        }
        downloadLabel="Job sheet"
        more={[
          { label: 'Add a call note', onClick: () => setNoting(true) },
          { label: 'Read a scanned packet', onClick: () => setPacket(true) },
          { label: 'Prepare for a meeting', onClick: () => setPrepping(true) },
          { label: 'Compare drawings', onClick: () => setComparing(true) },
        ]}
      />

      {comparing && <CompareJobFiles job={job} onClose={() => setComparing(false)} />}
      {packet && <PacketRead jobRef={job.ref} onClose={() => setPacket(false)} />}
      {noting && <CallNote jobRef={job.ref} onClose={() => setNoting(false)} />}
      {prepping && <PrepDialog kind="job" refId={job.ref} onClose={() => setPrepping(false)} />}

      <StageBar job={job} />
      <OrderJourney job={job} />
      {job.waiting_line && <p className="text-[13px] text-muted-foreground">{job.waiting_line}</p>}

      {(job.checks?.length ?? 0) > 0 && (
        <ul className="grid gap-1.5" aria-label="Checks">
          {job.checks!.map((c) => (
            <li
              key={c.key}
              className={cn(
                'rounded-md px-3 py-2 text-[13px]',
                c.level === 'warn' ? 'bg-warn-soft text-warn' : 'bg-muted text-muted-foreground',
              )}
            >
              {c.text}
            </li>
          ))}
        </ul>
      )}

      <JobChecklist
        job={job}
        stepExtras={
          beforeOrder
            ? {
                ask_vendors: <AskVendorsForPrice job={job} primary={job.next_steps?.[0]?.key === 'ask_vendor'} />,
                vendor_prices: <VendorQuoteButton job={job} />,
              }
            : undefined
        }
      />
      {hasChecklist && job.next_steps?.[0] && job.next_steps[0].key !== 'ask_vendor' && (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2 rounded-lg border bg-card px-3 py-2 text-[13px]" aria-label="What now">
          <span className="font-medium">What now</span>
          <span>{job.next_steps[0].text}</span>
          <span className="ml-auto">{nextButton(job.next_steps[0])}</span>
        </div>
      )}
      {!hasChecklist && (job.next_steps?.length ?? 0) > 0 && (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2 rounded-lg border bg-card px-3 py-2 text-[13px]" aria-label="What now">
          <span className="font-medium">What now</span>
          <ul className="flex flex-wrap gap-x-4 gap-y-1">
            {job.next_steps!.map((s, i) => (
              <li key={s.key} className={i === 0 ? 'font-medium text-foreground' : 'text-muted-foreground'}>
                {s.text}
              </li>
            ))}
          </ul>
          <span className="ml-auto flex flex-wrap items-center gap-2">
            {job.next_steps![0]?.key === 'ask_vendor' ? (
              <>
                <AskVendorsForPrice job={job} primary />
                <VendorQuoteButton job={job} />
              </>
            ) : (
              <>
                {job.next_steps!.slice(0, 1).map((s) => (
                  <Fragment key={s.key}>{nextButton(s)}</Fragment>
                ))}
                {beforeOrder && <AskVendorsForPrice job={job} />}
              </>
            )}
          </span>
        </div>
      )}

      {!hasChecklist && (job.next_steps?.length ?? 0) === 0 && <div>{beforeOrder && <AskVendorsForPrice job={job} />}</div>}

      <SectionTabs
        label="Job sections"
        value={section}
        onChange={setSection}
        tabs={[
          ['overview', 'Overview & Discussion'],
          ['engineering', 'Engineering & Files'],
          ['purchasing', 'Purchasing & Costing'],
          ['shipping', 'Shipping & Docs'],
        ]}
      />

      {section === 'overview' && (
        <>
          <RecordFields kind="job" refId={job.ref} title="Details (click to change)" />
          <JobStory job={job} />
          <GoTo
            links={[
              {
                label: 'Sales order',
                href: job.sales_order?.number ? `/orders?order=${encodeURIComponent(job.sales_order.number)}` : null,
              },
              { label: 'Quote request', href: job.rfq?.number ? '/orders?tab=rfqs' : null },
              { label: 'Shipments', href: (job.shipments?.length ?? 0) > 0 ? '/logistics' : null },
              { label: 'On the Jobs board', href: `/boards?board=jobs&q=${encodeURIComponent(job.ref)}` },
              { label: 'Mill certificates', href: '/logistics?section=certificates' },
            ]}
          />
          <div className="grid gap-4 lg:grid-cols-2">
            <Card
              title="Waiting on"
              empty={
                (job.purchase_orders ?? []).some((p) => String(p.status ?? '').toUpperCase() !== 'DRAFT')
                  ? 'No approvals or replies are waiting. See "Where each vendor order stands" above for the next step.'
                  : 'Nothing is waiting right now.'
              }
            >
              {(job.waiting?.length ?? 0) > 0 ? (
                <ul className="grid gap-2 text-[13px]">
                  {job.waiting!.map((w, i) => (
                    <li key={i} className="flex flex-wrap items-baseline gap-2">
                      <span className="font-medium">{w.what}</span>
                      {w.who && <span className="text-muted-foreground">{w.who}</span>}
                      {w.since && <span className="text-xs text-muted-foreground">{since(w.since)}</span>}
                      {w.action_id && hasRole('MANAGER') && (
                        <Link href="/inbox?show=approvals" className="ml-auto text-xs underline">
                          Open in Approvals
                        </Link>
                      )}
                    </li>
                  ))}
                </ul>
              ) : undefined}
            </Card>
            {(job.making ?? []).some((m) => m.sentence) && (
              <Card title="Being made">
                <ul className="grid gap-1 text-[13px]">
                  {job
                    .making!.filter((m) => m.sentence)
                    .map((m, i) => (
                      <li key={i}>
                        <span className="font-medium">{m.vendor ?? 'Vendor'}</span>
                        {m.po_number ? ` · PO ${m.po_number}` : ''}: {m.sentence}
                      </li>
                    ))}
                </ul>
              </Card>
            )}
            <ThreadSummary job={job} />
            <Card title="Drafts & waiting changes" empty="No drafts or waiting changes yet.">
              {drafts.length > 0 ? (
                <ul className="divide-y text-[13px]">
                  {drafts.map((d) => (
                    <li key={d.id} className="flex flex-wrap items-center gap-2 py-1.5 first:pt-0 last:pb-0">
                      <span>{d.summary}</span>
                      <ToneBadge tone={d.status === 'PENDING' ? 'warn' : 'neutral'}>
                        {d.status === 'PENDING' ? 'Waiting for your OK' : d.status.toLowerCase()}
                      </ToneBadge>
                    </li>
                  ))}
                  <li className="pt-1.5 text-xs">
                    <Link href="/inbox?show=approvals" className="underline">
                      Open Approvals
                    </Link>
                  </li>
                </ul>
              ) : undefined}
            </Card>
          </div>
          {job.thread ? (
            <div id="item-thread" className="grid gap-2">
              <h3 className="text-sm font-semibold">Files &amp; discussion</h3>
              <UpdatesPanel
                itemType={job.thread.entity === 'rfq' ? 'rfq' : (job.thread.entity as 'order')}
                itemRef={String(job.thread.id)}
                shipments={shipOptions}
              />
            </div>
          ) : null}
          <Tags kind="job" refId={job.ref} />
          <details className="rounded-lg border bg-card/60 px-3 py-2">
            <summary className="cursor-pointer text-xs font-medium text-muted-foreground">Technical log &amp; history</summary>
            <div className="mt-3 grid gap-3">
              <SinceStrip kind="job" refId={job.ref} />
              <AutomationLog jobRef={job.ref} />
            </div>
          </details>
        </>
      )}

      {section === 'engineering' && (
        <>
          <div className="grid gap-4 lg:grid-cols-2">
            <Card title="Design">
              <Button size="xs" variant="outline" className="mb-2 justify-self-start" onClick={() => setComparing(true)}>
                Compare drawings
              </Button>
              <div className="grid gap-2 text-[13px]">
                {approved ? (
                  <p className="flex items-center gap-2">
                    <ToneBadge tone="ok">Approved</ToneBadge>
                    <span className="text-muted-foreground">
                      by {job.design?.approved_by} · {dateTime(job.design?.approved_at)}
                    </span>
                  </p>
                ) : (
                  <p className="text-muted-foreground">
                    Not approved yet. Purchase orders for this job stay locked until a manager approves the design.
                  </p>
                )}
                {(job.design?.files?.length ?? 0) > 0 ? (
                  <div className="flex flex-wrap gap-1.5">
                    {job.design!.files!.map((f) => (
                      <FileChip key={f.id} file={{ id: Number(f.id), filename: f.name, size: f.size ?? 0 }} />
                    ))}
                  </div>
                ) : (
                  <p className="text-xs text-muted-foreground">
                    No design files yet. Add them in the Files box below; they go to the vendor with the purchase order.
                  </p>
                )}
                {!approved && hasRole('MANAGER') && (
                  <Button
                    size="sm"
                    className="justify-self-start"
                    disabled={approve.isPending}
                    onClick={() => {
                      void ask('Approve this design? Purchase orders for the job can then go to the vendor.').then((yes) => {
                        if (yes) approve.mutate();
                      });
                    }}
                  >
                    {approve.isPending && <Loader2 className="animate-spin" />}
                    Approve the design
                  </Button>
                )}
              </div>
            </Card>
            <SeenBefore job={job} />
            {showGatesAndPayments ? (
              <>
                <GatesCard job={job} />
                <RedactionPanel job={job} />
              </>
            ) : (
              <Card title="Engineer checks & drawings">
                <p className="text-xs text-muted-foreground">
                  Hidden for {PATH_LABEL[job.fulfilment_path ?? ''] ?? 'US'} shipments so the screen stays focused.
                </p>
                <Button size="xs" variant="outline" className="justify-self-start" onClick={() => setShowOverseas(true)}>
                  Show gates &amp; redaction
                </Button>
              </Card>
            )}
          </div>
          <ResearchCard job={job} />
          {job.thread ? (
            <div className="grid gap-2">
              <h3 className="text-sm font-semibold">Files &amp; engineering discussion</h3>
              <UpdatesPanel
                itemType={job.thread.entity === 'rfq' ? 'rfq' : (job.thread.entity as 'order')}
                itemRef={String(job.thread.id)}
                shipments={shipOptions}
              />
            </div>
          ) : null}
        </>
      )}

      {section === 'purchasing' && (
        <div className="grid gap-4 lg:grid-cols-2">
          <div className="lg:col-span-2">
            <QuoteSheetCard job={job} />
          </div>
          <PurchaseOrders job={job} />
          {showGatesAndPayments ? (
            <PaymentsCard job={job} />
          ) : (
            <Card title="Payment splits">
              <p className="text-xs text-muted-foreground">Hidden for {PATH_LABEL[job.fulfilment_path ?? ''] ?? 'US'} shipments.</p>
              <Button size="xs" variant="outline" className="justify-self-start" onClick={() => setShowOverseas(true)}>
                Show payment splits
              </Button>
            </Card>
          )}
          <SalesOrderCard job={job} />
        </div>
      )}

      {section === 'shipping' && (
        <>
          <div className="grid gap-4 lg:grid-cols-2">
            <Card title="Shipments" empty="Nothing has shipped yet.">
              {ships.length > 0 ? (
                <ul className="divide-y text-[13px]">
                  {ships.map((s, i) => (
                    <li key={i} className="flex flex-wrap items-center gap-2 py-1.5 first:pt-0 last:pb-0">
                      <Link href={s.id ? `/shipments?id=${encodeURIComponent(String(s.id))}` : '/shipments'} className="underline">
                        {pick(s, ['reference', 'container', 'booking', 'tracking', 'id']) || 'Shipment'}
                      </Link>
                      {pick(s, ['status']) && <ToneBadge>{words(pick(s, ['status']))}</ToneBadge>}
                      {pick(s, ['eta', 'eta_current', 'eta_original']) && (
                        <span className="text-xs text-muted-foreground">
                          arrives {day(pick(s, ['eta', 'eta_current', 'eta_original']))}
                        </span>
                      )}
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="text-sm text-muted-foreground">Nothing has shipped yet.</p>
              )}
              {hasRole('OPERATOR') && <AddJobShipment job={job} />}
            </Card>
          </div>
          <JobPacket job={job} />
        </>
      )}
    </div>
  );
}

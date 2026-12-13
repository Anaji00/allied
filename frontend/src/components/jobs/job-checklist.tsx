'use client';

import { useState, type ReactNode } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { useRouter } from 'next/navigation';
import { Check, Circle, Lock, Minus } from 'lucide-react';
import { toast } from 'sonner';
import { Field } from '@/components/data/filters';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import { useAuth } from '@/context/AuthContext';
import { authFetch } from '@/lib/api';
import { ask } from '@/lib/ask';
import { PartPickDialog } from './part-pick-dialog';
import { FreightRequest } from './freight-request';
import { draftReply } from '@/lib/draft-reply';
import { RfqAddressDialog } from '@/components/data/rfq-address-dialog';
import type { Job, ChecklistAction, ChecklistStep } from './job-types';

type Reply = {
  detail?: unknown;
  message?: string;
  preview?: boolean;
  version?: string;
  made?: boolean;
  steps?: { label?: string; will?: string }[];
  vendor_pos?: { skipped?: { vendor?: string | null; reason?: string }[] };
  monday?: { skipped?: string };
  skipped?: { what?: string; reason?: string }[];
  ready?: boolean;
  confirm?: { body?: { version?: string } } | null;
  lines?: {
    description?: string;
    quantity?: number | string;
    matched?: unknown;
    needs_part?: boolean;
    pick_refused?: boolean;
    part_candidates?: { name: string; description?: string; why?: string }[];
  }[];
};

async function send(a: { method: string; path: string }, body?: Record<string, unknown>) {
  const res = await authFetch(a.path, {
    method: a.method,
    headers: body ? { 'Content-Type': 'application/json' } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  }).catch(() => null);
  const out = (await res?.json().catch(() => null)) as Reply | null;
  return { ok: Boolean(res?.ok), out };
}

/** The job's steps in the order Allied works them. Each says if it is done, ready, or locked and why, with its one next click. */
export function JobChecklist({ job, stepExtras }: { job: Job; stepExtras?: Record<string, ReactNode> }) {
  const steps = job.checklist ?? [];
  const router = useRouter();
  const client = useQueryClient();
  const { hasRole } = useAuth();
  const [input, setInput] = useState<{ step: ChecklistStep; action: ChecklistAction; kind: 'make' | 'override' } | null>(null);
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const [pick, setPick] = useState<{ lines: NonNullable<Reply['lines']>; resolve: (v: Record<string, string> | null) => void } | null>(
    null,
  );
  const [needAddr, setNeedAddr] = useState<string | null>(null);
  if (steps.length === 0) return null;
  const refresh = () => {
    void client.invalidateQueries({ queryKey: ['jobs'] });
    void client.invalidateQueries({ queryKey: ['today'] });
  };

  async function open(a: ChecklistAction) {
    if (a.method === 'LINK' && a.path) return router.push(a.path);
    if (a.method === 'GET' && a.path) {
      const res = await authFetch(a.path).catch(() => null);
      if (!res?.ok) return toast.error('That didn’t open', { description: `(${res?.status ?? 'no answer'})` });
      return void window.open(URL.createObjectURL(await res.blob()), '_blank');
    }
  }

  async function makeJob() {
    if (!input?.action.path) return;
    setBusy(true);
    const base = { ...(input.action.body ?? {}), customer_reference: text.trim() };
    const choices: Record<string, string> = {};
    let first = await send({ method: input.action.method, path: input.action.path }, { ...base, confirm: false });
    // A line that matches no catalog part has to be picked first; a pick changes the preview, so it is asked for again.
    while (first.ok && first.out?.ready === false && (first.out?.lines ?? []).some((l) => l.needs_part)) {
      // A line that still needs a part after we sent a pick for it means the pick was refused.
      const shown = first.out!.lines!.map((l, i) => ({
        ...l,
        pick_refused: l.pick_refused || (l.needs_part && Boolean(choices[String(i + 1)])),
      }));
      const got = await new Promise<Record<string, string> | null>((resolve) => setPick({ lines: shown, resolve }));
      setPick(null);
      if (!got) return setBusy(false);
      Object.assign(choices, got);
      first = await send({ method: input.action.method, path: input.action.path }, { ...base, part_choices: choices, confirm: false });
    }
    if (first.ok && first.out?.ready === false) {
      setBusy(false);
      return toast.error('The job was not made', { description: first.out?.message ?? 'Something still needs fixing first.' });
    }
    const p = first.out;
    const all = [
      ...(p?.skipped ?? []).map((k) => `${k.what ? `${k.what}: ` : ''}${k.reason ?? ''}`),
      ...(p?.vendor_pos?.skipped ?? []).map((k) => `${k.vendor ? `${k.vendor}: ` : ''}${k.reason ?? ''}`),
      ...(p?.monday?.skipped ? [p.monday.skipped] : []),
    ];
    // The same reason can arrive twice, once with a heading in front of it.
    const skipped = all.filter((l, i) => !all.some((o, j) => j !== i && o !== l && o.endsWith(l)) && all.indexOf(l) === i);
    const yes = await ask('This is what will be made. Nothing is sent to monday or to any vendor.', {
      title: 'Make the job?',
      yes: 'Yes, make the job',
      details: [
        { heading: 'Will be made', lines: (p?.steps ?? []).map((x) => `${x.label ?? ''}${x.will ? `: ${x.will}` : ''}`) },
        { heading: 'Left out', lines: skipped },
      ],
    });
    if (!yes) return setBusy(false);
    const second = await send(
      { method: input.action.method, path: input.action.path },
      {
        ...base,
        ...(Object.keys(choices).length ? { part_choices: choices } : {}),
        confirm: true,
        version: first.out?.confirm?.body?.version ?? first.out?.version,
      },
    );
    setBusy(false);
    if (!second.ok)
      return toast.error('The job was not made', { description: typeof second.out?.detail === 'string' ? second.out.detail : undefined });
    toast.success(second.out?.message ?? 'The job is made');
    setInput(null);
    setText('');
    refresh();
  }

  async function override() {
    if (!input) return;
    // The server names the purchase order on the step. Only if it does not do we fall back to the first open one.
    const a = input.action;
    const fallback = (job.purchase_orders ?? []).find((p) => p.status !== 'CANCELLED');
    const path = a.path ?? (fallback ? `/api/v1/purchase-orders/${fallback.id}/approve` : null);
    if (!path)
      return toast.error('There is no purchase order to approve yet', { description: 'Make the purchase order first, then go ahead.' });
    setBusy(true);
    const r = await send({ method: a.method || 'POST', path }, { ...(a.body ?? {}), override_reason: text.trim() });
    setBusy(false);
    if (!r.ok) return toast.error('It was not approved', { description: typeof r.out?.detail === 'string' ? r.out.detail : undefined });
    toast.success('Approved, with your reason on record');
    setInput(null);
    setText('');
    refresh();
  }

  return (
    <section className="grid gap-1 rounded-lg border bg-card px-3 py-2.5 text-[13px]" aria-label="Steps for this job">
      <h2 className="flex flex-wrap items-baseline gap-x-3 font-medium">
        Steps for this job
        {job.time_saved?.text && <span className="text-xs font-normal text-muted-foreground">{job.time_saved.text}</span>}
      </h2>
      {job.rfq?.id != null && hasRole('OPERATOR') && (
        <Button
          size="xs"
          variant="outline"
          className="justify-self-start"
          onClick={() =>
            void draftReply(
              'rfq',
              String(job.rfq!.id),
              (h) => router.push(h),
              (m) => setNeedAddr(m),
            )
          }
        >
          Draft a reply to the customer
        </Button>
      )}
      <ol className="grid gap-1.5">
        {steps.map((s) => {
          const a = s.action;
          const canAct =
            a && s.state === 'ready' && !stepExtras?.[s.key] && s.key !== 'freight_quote' && (!a.role || hasRole(a.role as 'MANAGER'));
          return (
            <li key={s.key} className="flex flex-wrap items-center gap-x-3 gap-y-1">
              {s.state === 'done' ? (
                <Check className="size-4 text-ok" aria-label="Done" />
              ) : s.state === 'ready' ? (
                <Circle className="size-4 text-foreground" aria-label="Ready" />
              ) : s.state === 'skipped' ? (
                <Minus className="size-4 text-muted-foreground" aria-label="Not needed" />
              ) : (
                <Lock className="size-4 text-muted-foreground" aria-label="Waiting" />
              )}
              <span className={s.state === 'locked' || s.state === 'skipped' ? 'text-muted-foreground' : 'font-medium'}>{s.label}</span>
              {s.why && <span className="min-w-0 flex-1 text-xs text-muted-foreground">{s.why}</span>}
              {canAct && (
                <Button
                  size="xs"
                  variant="outline"
                  onClick={() => {
                    // "Add the lines" belongs to the purchase order card in Purchasing, not to a text box here.
                    if (a.needs_input?.includes('lines')) {
                      window.dispatchEvent(new CustomEvent('allied:job-section', { detail: { section: 'purchasing' } }));
                      return;
                    }
                    if (a.needs_input?.length) {
                      setText('');
                      setInput({ step: s, action: a, kind: 'make' });
                    } else void open(a);
                  }}
                >
                  {a.label}
                </Button>
              )}
              {s.state !== 'skipped' && stepExtras?.[s.key]}
              {s.key === 'freight_quote' && s.state === 'ready' && a?.path && hasRole('OPERATOR') && (
                <FreightRequest action={a} onDone={refresh} />
              )}
              {s.state === 'done' && a && a.method === 'LINK' && (
                <Button size="xs" variant="ghost" onClick={() => void open(a)}>
                  Open
                </Button>
              )}
              {s.state === 'locked' &&
                hasRole('MANAGER') &&
                (s.overrides?.length ? s.overrides : s.override ? [s.override] : []).map((o, n, all) => (
                  <Button
                    key={String(o.po_id ?? n)}
                    size="xs"
                    variant="outline"
                    onClick={() => {
                      setText('');
                      setInput({ step: s, action: o, kind: 'override' });
                    }}
                  >
                    {all.length > 1 && o.vendor ? `${o.label} (${o.vendor})` : o.label}
                  </Button>
                ))}
              {s.state === 'locked' && s.ask_a_manager && !hasRole('MANAGER') && (
                <span className="w-full pl-7 text-xs text-muted-foreground">{s.ask_a_manager.text}</span>
              )}
            </li>
          );
        })}
      </ol>
      {pick && <PartPickDialog lines={pick.lines} onDone={(v) => pick.resolve(v)} />}
      {needAddr !== null && job.rfq?.id != null && (
        <RfqAddressDialog
          rfqId={String(job.rfq.id)}
          message={needAddr}
          onClose={() => setNeedAddr(null)}
          onSaved={() => {
            setNeedAddr(null);
            void draftReply('rfq', String(job.rfq!.id), (h) => router.push(h));
          }}
        />
      )}
      {input && (
        <Dialog open onOpenChange={(o) => !o && setInput(null)}>
          <DialogContent className="sm:max-w-md">
            <DialogHeader>
              <DialogTitle>{input.kind === 'make' ? 'Make the job' : input.action.label}</DialogTitle>
              <DialogDescription>
                {input.kind === 'make'
                  ? 'Type the customer’s PO number. You will see what will be made before anything is.'
                  : 'Say why in a sentence. It is written to the audit log with your name.'}
              </DialogDescription>
            </DialogHeader>
            <Field label={input.kind === 'make' ? 'Customer’s PO number' : 'Why are you going ahead?'}>
              {input.kind === 'make' ? (
                <Input autoFocus value={text} onChange={(e) => setText(e.target.value)} />
              ) : (
                <Textarea rows={3} autoFocus value={text} onChange={(e) => setText(e.target.value)} />
              )}
            </Field>
            <DialogFooter>
              <Button variant="ghost" onClick={() => setInput(null)}>
                Not now
              </Button>
              <Button
                disabled={busy || text.trim().length < (input.kind === 'make' ? 1 : 5)}
                onClick={() => void (input.kind === 'make' ? makeJob() : override())}
              >
                {input.kind === 'make' ? 'See what will be made' : 'Go ahead'}
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      )}
    </section>
  );
}

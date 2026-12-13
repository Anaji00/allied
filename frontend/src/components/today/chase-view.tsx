'use client';

import { saveAddress } from '@/lib/save-address';
import { useState } from 'react';
import Link from 'next/link';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useRouter } from 'next/navigation';
import { toast } from 'sonner';
import { EmptyState, RowsSkeleton } from '@/components/data/states';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { authFetch } from '@/lib/api';
import { money } from '@/lib/format';
import { useUndoQueue } from '@/lib/undo';
import { cn } from '@/lib/utils';
import { T } from '@/components/t';

type Action = { label: string; method: string; path: string; body?: unknown };
type Row = {
  id: string;
  kind: 'ball' | 'chase';
  who: string;
  role?: string;
  owes?: string;
  what: string;
  days_waiting?: number;
  age?: string;
  link?: string;
  /** For a vendor order: which vendor, which PO and job, what is on it, where to open it. The amount is sent to managers only. */
  vendor?: string | null;
  po_number?: string | null;
  job_ref?: string | null;
  open_link?: string | null;
  line_summary?: string | null;
  amount?: string | number | null;
  overdue?: boolean;
  draft_id?: string | number | null;
  draft_summary?: string;
  /** Why this row counts as waiting or to chase, in the server's words. */
  basis?: string;
  send?: Action | null;
  dismiss?: Action | null;
  /** One press makes a DRAFT chase to the vendor; nothing is sent until the person approves it in Email. */
  chase?: Action | null;
};
type NeedsAddress = {
  action: Action;
  vendor: string;
  vendor_id?: string | null;
  can_save?: boolean;
  message?: string;
  /** For a vendor not on the list, a manager gets the add action; everyone else gets who to ask. */
  add_action?: { label: string; method: string; path: string; body?: Record<string, unknown> } | null;
  ask_a_manager?: { text?: string; who?: string } | null;
  suggestions?: { vendor_id: string; vendor_name: string; email?: string | null; reason: string }[];
  /** One-press ways to use a listed address: each is posted as it is. */
  use_actions?: { label: string; method: string; path: string; body?: unknown }[];
};
// Every vendor chase posts to the same path; the body says which order it is for.
const chaseKey = (a: { path: string; body?: unknown }) => `${a.path}${JSON.stringify(a.body ?? null)}`;
type Chase = {
  totals?: { chase?: number; chase_people?: number };
  total: number;
  with_draft: number;
  items: Row[];
  already_above?: number;
  above_items?: Row[];
};

/**
 * Everyone who owes us something, oldest first: vendors, customers, carriers. Where the app has already written a follow-up,
 * press Send or Dismiss on the line. A follow-up goes out only when you press Send, with a few seconds to undo.
 */
/** `audience` keeps vendor chases on the Vendors tab and everyone else on the Quotes tab; without it every row shows. */
export function ChaseView({ audience }: { audience?: 'vendor' | 'other' } = {}) {
  const router = useRouter();
  const client = useQueryClient();
  const undo = useUndoQueue();
  const [gone, setGone] = useState<Set<string>>(() => new Set());
  const [drafted, setDrafted] = useState<Set<string>>(() => new Set());
  const [needs, setNeeds] = useState<NeedsAddress | null>(null);
  const [email, setEmail] = useState('');
  /** The server's preview of adding a vendor: shown once, and the person confirms it. */
  const [preview, setPreview] = useState<{ version: string; message?: string; similar?: { name?: string; email?: string }[] } | null>(null);
  const q = useQuery({
    queryKey: ['chase'],
    queryFn: async (): Promise<Chase | null> => {
      const res = await authFetch('/api/v1/chase', { cache: 'no-store' }).catch(() => null);
      return res?.ok ? ((await res.json()) as Chase) : null;
    },
    refetchInterval: 60_000,
    retry: false,
  });

  function run(row: Row, a: Action, verb: string) {
    setGone((g) => new Set(g).add(row.id));
    const back = () =>
      setGone((g) => {
        const n = new Set(g);
        n.delete(row.id);
        return n;
      });
    undo(`${verb}: ${row.who}, ${row.what}`, {
      dropOnLeave: /send/i.test(verb),
      commit: async (keepalive) => {
        const res = await authFetch(a.path, {
          method: a.method,
          headers: a.body ? { 'Content-Type': 'application/json' } : undefined,
          body: a.body ? JSON.stringify(a.body) : undefined,
          keepalive,
        });
        if (!res.ok) {
          const d = await res
            .json()
            .then((j) => j?.detail)
            .catch(() => null);
          throw new Error(typeof d === 'string' ? d : `That didn’t work (${res.status}).`);
        }
        void client.invalidateQueries({ queryKey: ['chase'] });
        void client.invalidateQueries({ queryKey: ['today'] });
      },
      onUndo: back,
      onError: (e) => {
        back();
        toast.error('That didn’t go through', { description: e instanceof Error ? e.message : undefined });
      },
    });
  }

  async function makeChase(a: Action) {
    if (drafted.has(chaseKey(a))) return router.push('/secretary/mail?tab=drafts');
    const res = await authFetch(a.path, {
      method: a.method,
      headers: a.body ? { 'Content-Type': 'application/json' } : undefined,
      body: a.body ? JSON.stringify(a.body) : undefined,
    }).catch(() => null);
    const out = (await res?.json().catch(() => null)) as {
      drafted?: boolean;
      needs_address?: boolean;
      vendor?: string;
      vendor_id?: string | null;
      can_save?: boolean;
      action?: NeedsAddress['add_action'];
      ask_a_manager?: NeedsAddress['ask_a_manager'];
      suggestions?: NeedsAddress['suggestions'];
      use_actions?: NeedsAddress['use_actions'];
      message?: string;
      detail?: unknown;
    } | null;
    if (!res?.ok)
      return toast.error('The chase was not drafted', { description: typeof out?.detail === 'string' ? out.detail : undefined });
    if (out?.needs_address) {
      setEmail('');
      setPreview(null);
      return setNeeds({
        action: a,
        vendor: out.vendor ?? 'this vendor',
        vendor_id: out.vendor_id,
        can_save: out.can_save,
        message: out.message,
        add_action: out.action,
        ask_a_manager: out.ask_a_manager,
        suggestions: out.suggestions,
        use_actions: out.use_actions,
      });
    }
    setDrafted((d) => new Set(d).add(chaseKey(a)));
    toast.success('Chase drafted', {
      description: 'Waiting for your OK. Nothing was sent.',
      action: {
        label: 'Review & send',
        onClick: () => {
          router.push('/secretary/mail?tab=drafts');
        },
      },
    });
    void client.invalidateQueries({ queryKey: ['chase'] });
  }

  /** A vendor not on the vendor list: preview what would be added, auto-confirm when no similar vendor conflicts, then run the chase. Managers only. */
  async function addVendor() {
    const act = needs?.add_action;
    if (!needs || !act) return;
    const send = (extra: Record<string, unknown>) =>
      authFetch(act.path, {
        method: act.method,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...(act.body ?? {}), email: email.trim(), ...extra }),
      }).catch(() => null);
    let res = await send(preview ? { confirm: true, version: preview.version } : {});
    let out = (await res?.json().catch(() => null)) as {
      added?: boolean;
      version?: string;
      message?: string;
      similar?: { name?: string; email?: string }[];
      redraft?: Action;
      detail?: unknown;
    } | null;
    if (!res?.ok) return toast.error('The vendor was not added', { description: typeof out?.detail === 'string' ? out.detail : undefined });
    if (!out?.added && (!out?.similar || out.similar.length === 0) && out?.version) {
      res = await send({ confirm: true, version: out.version });
      out = (await res?.json().catch(() => null)) as typeof out;
      if (!res?.ok)
        return toast.error('The vendor was not added', { description: typeof out?.detail === 'string' ? out.detail : undefined });
    }
    if (!out?.added) return setPreview({ version: out?.version ?? '', message: out?.message, similar: out?.similar });
    setNeeds(null);
    setPreview(null);
    toast.success(out.message ?? `${needs.vendor} is on the vendor list`);
    void makeChase(out.redraft ?? needs.action);
  }

  async function saveVendorAddress() {
    if (!needs?.vendor_id || !email.trim()) return;
    const err = await saveAddress(
      { method: 'PATCH', path: `/api/v1/records/vendor/${encodeURIComponent(needs.vendor_id)}`, body: { field: 'email' } },
      { email },
    );
    if (err) return toast.error('The address was not saved', { description: err });
    const again = needs.action;
    setNeeds(null);
    toast.success('Address saved on the vendor list');
    void makeChase(again);
  }

  if (q.isPending) return <RowsSkeleton rows={6} />;
  if (!q.data)
    return <EmptyState title="Not ready yet">This list shows here once it is turned on. Ask whoever looks after the app.</EmptyState>;
  const isVendor = (r: Row) => /vendor/i.test(r.role ?? '') || Boolean(r.vendor);
  const rows = q.data.items.filter((r) => !gone.has(r.id) && (!audience || (audience === 'vendor') === isVendor(r)));
  const above = (q.data.above_items ?? []).filter((r) => !gone.has(r.id) && (!audience || (audience === 'vendor') === isVendor(r)));
  const renderRow = (r: Row) => (
    <li key={r.id} className="flex flex-wrap items-center gap-x-3 gap-y-1.5 px-3 py-2.5">
      <span className={cn('size-2 shrink-0 rounded-full', r.overdue ? 'bg-bad' : 'bg-border')} aria-hidden />
      <div className="grid min-w-0 flex-1 gap-0.5">
        <span className="text-[13px] font-medium">
          {r.who}
          {r.role ? <span className="font-normal text-muted-foreground"> ({r.role})</span> : null}: {r.what}
        </span>
        <span className="text-xs text-muted-foreground">
          {[
            r.po_number && !r.what.includes(r.po_number) ? `PO ${r.po_number}` : '',
            r.line_summary,
            r.amount != null && r.amount !== '' ? (typeof r.amount === 'number' ? money(r.amount) : r.amount) : '',
            r.owes,
            r.age ?? (r.days_waiting != null ? `${r.days_waiting} days` : ''),
            r.draft_summary,
            r.basis,
          ]
            .filter(Boolean)
            .join(' · ')}
        </span>
      </div>
      {r.send && (
        <Button size="sm" onClick={() => run(r, r.send!, 'Sending')}>
          {r.send.label}
        </Button>
      )}
      {r.chase && !r.send && (
        <Button
          size="sm"
          variant="outline"
          title="Makes a draft. You read it and approve it in Email."
          onClick={() => void makeChase(r.chase!)}
        >
          {drafted.has(chaseKey(r.chase)) ? 'Drafted · Review' : r.chase.label}
        </Button>
      )}
      {r.dismiss && (
        <Button size="sm" variant="ghost" onClick={() => run(r, r.dismiss!, 'Dismissing')}>
          {r.dismiss.label}
        </Button>
      )}
      {(r.open_link ?? r.link) && (
        <Link href={(r.open_link ?? r.link)!} className="text-xs text-muted-foreground underline-offset-2 hover:underline">
          <T>Open</T>
        </Link>
      )}
      {r.job_ref && (
        <Link href={`/jobs/${encodeURIComponent(r.job_ref)}`} className="text-xs text-muted-foreground underline-offset-2 hover:underline">
          Open the job
        </Link>
      )}
    </li>
  );
  return (
    <div className="grid min-w-0 gap-4">
      <Dialog open={needs != null} onOpenChange={(o) => !o && setNeeds(null)}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>No email address for {needs?.vendor}</DialogTitle>
            <DialogDescription>
              {needs?.add_action
                ? 'This vendor is not on the vendor list yet. Type their email to add them, and the chase is drafted. Nothing is sent.'
                : needs?.can_save
                  ? 'Type it once and it is kept on the vendor list. Then the chase is drafted. Nothing is sent.'
                  : (needs?.ask_a_manager?.text ?? 'Ask a manager to add the vendor’s address on the vendor list, then press Chase again.')}
            </DialogDescription>
          </DialogHeader>
          {(needs?.add_action || (needs?.can_save && needs.vendor_id)) && (
            <Input
              type="email"
              autoFocus
              placeholder="name@vendor.com"
              value={email}
              onChange={(e) => {
                setEmail(e.target.value);
                setPreview(null);
              }}
            />
          )}
          {preview && (
            <div className="grid gap-1 rounded-md bg-warn-soft px-3 py-2 text-xs text-warn">
              <span className="font-medium">{preview.message ?? 'Check this, then press Yes, add them.'}</span>
              {(preview.similar ?? []).map((v, i) => (
                <span key={i}>
                  Already listed, maybe the same: {v.name}
                  {v.email ? `, ${v.email}` : ''}
                </span>
              ))}
            </div>
          )}
          {(needs?.suggestions?.length ?? 0) > 0 && (
            <div className="grid gap-1 text-xs text-muted-foreground">
              <span>Maybe the vendor is listed under another name:</span>
              {needs!.suggestions!.map((s) => (
                <span key={s.vendor_id}>
                  {s.vendor_name}
                  {s.email ? `, ${s.email}` : ''} ({s.reason})
                </span>
              ))}
            </div>
          )}
          {(needs?.use_actions?.length ?? 0) > 0 && (
            <div className="flex flex-wrap gap-2">
              {needs!.use_actions!.map((u, i) => (
                <Button
                  key={i}
                  size="sm"
                  variant="outline"
                  onClick={async () => {
                    const res = await authFetch(u.path, {
                      method: u.method,
                      headers: u.body ? { 'Content-Type': 'application/json' } : undefined,
                      body: u.body ? JSON.stringify(u.body) : undefined,
                    }).catch(() => null);
                    const out = (await res?.json().catch(() => null)) as { detail?: unknown } | null;
                    if (!res?.ok)
                      return toast.error('That did not work', { description: typeof out?.detail === 'string' ? out.detail : undefined });
                    toast.success('Done: the chase is drafted from that address', {
                      description: 'It waits for your OK. Nothing was sent.',
                    });
                    setNeeds(null);
                    void client.invalidateQueries({ queryKey: ['chase'] });
                    void client.invalidateQueries({ queryKey: ['today'] });
                  }}
                >
                  {u.label}
                </Button>
              ))}
            </div>
          )}
          <DialogFooter>
            <Button variant="ghost" onClick={() => setNeeds(null)}>
              {needs?.add_action || needs?.can_save ? 'Cancel' : 'Close'}
            </Button>
            {needs?.can_save && needs.vendor_id && !needs.add_action && (
              <Button disabled={!email.trim()} onClick={() => void saveVendorAddress()}>
                Save and draft the chase
              </Button>
            )}
            {needs?.add_action && (
              <Button disabled={!email.trim()} onClick={() => void addVendor()}>
                {preview ? 'Yes, add them and draft the chase' : 'Check and add this vendor'}
              </Button>
            )}
          </DialogFooter>
        </DialogContent>
      </Dialog>
      <p className="text-sm text-muted-foreground" title="Items we can chase, and how many different people they come from.">
        {rows.length === 0
          ? above.length > 0
            ? 'Everyone who owes us something is already in Needs you.'
            : 'Nobody owes us anything right now.'
          : `${q.data.totals?.chase && q.data.totals?.chase_people ? `${q.data.totals.chase} item${q.data.totals.chase === 1 ? '' : 's'} from ${q.data.totals.chase_people} ${q.data.totals.chase_people === 1 ? 'person' : 'people'}` : `${rows.length} ${rows.length === 1 ? 'person owes' : 'people owe'} us something`}, oldest first.${q.data.with_draft ? ` ${q.data.with_draft} already ${q.data.with_draft === 1 ? 'has' : 'have'} a follow-up written for you to send.` : ''}`}
      </p>
      <ul className="grid divide-y rounded-lg border bg-card" aria-label="People who owe us something">
        {rows.map((r) => renderRow(r))}
      </ul>
      {above.length > 0 && (
        <details className="rounded-lg border bg-card">
          <summary className="cursor-pointer px-3 py-2 text-[13px] text-muted-foreground hover:text-foreground">
            Already in Needs you ({above.length})
          </summary>
          <ul className="grid divide-y border-t" aria-label="Already in Needs you">
            {above.map((r) => renderRow(r))}
          </ul>
        </details>
      )}
    </div>
  );
}

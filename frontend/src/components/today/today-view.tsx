'use client';

import { RfqAddressDialog } from '@/components/data/rfq-address-dialog';
import { useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import { MoreHorizontal } from 'lucide-react';
import { RowsSkeleton } from '@/components/data/states';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu';
import { useInbox } from '@/components/inbox/use-inbox';
import { BallCard } from './ball-card';
import { fetchMyDay } from './my-day-fetch';
import { InboxView } from '@/components/inbox/inbox-view';
import { authFetch } from '@/lib/api';
import { ask } from '@/lib/ask';
import { useUndoQueue } from '@/lib/undo';
import { money } from '@/lib/format';
import { cn } from '@/lib/utils';
import { T } from '@/components/t';
import { PoEmailDialog } from './po-email-dialog';

type Action = { label: string; method: 'POST' | 'LINK' | string; path: string; body?: unknown };
type Row = {
  id: string;
  kind: string;
  sentence: string;
  reason?: string;
  primary_action?: Action | null;
  other_actions?: Action[];
  link?: string;
  age?: string;
  severity?: 'high' | 'normal' | 'low';
  /** Approve-a-purchase-order rows say what is being approved. The amount is sent to managers only. */
  vendor?: string | null;
  job_ref?: string | null;
  line_summary?: string | null;
  amount?: number | string | null;
  currency?: string | null;
  open_link?: string | null;
  /** Where the purchase order will go, and whether the person must be asked first. */
  email?: string | null;
  vendor_id?: number | null;
  approved_not_sent?: boolean;
  confirm_needed?: { required?: boolean; why?: string } | null;
  /** A quote request with no customer address: ask for it first, then take it and reply. */
  needs_address?: boolean;
  /** A saved address the customer may be reached at, and where it came from. */
  address_hint?: { email?: string; email_source?: string } | null;
  /** An address from a request nobody has confirmed: offered as "use this?", never used by itself. */
  address_suggestion?: { email?: string; email_source?: string } | null;
  /** What the other rows about the same quote said; they are folded into this one. */
  also?: (string | { sentence?: string })[] | null;
  count?: number;
};
type MyDay = {
  total: number;
  need_action?: number;
  items: Row[];
  scanning?: boolean;
  stale?: boolean;
  as_of?: string;
  time_saved?: { text?: string; minutes_saved?: number } | null;
};
type Brief = { headline: string; count: number; items: { sentence: string; link?: string }[] };

/**
 * Today: one list of everything waiting on you, oldest and most urgent first. Each line says what it is, where it came from,
 * and has one button for the next step. A line goes away when it is done. The detailed view with filters is one click away.
 */
/** A quote request's title opens the request itself (its panel), not an empty Orders list. */
function rowLink(r: { link?: string | null; primary_action?: { path: string } | null }): string | undefined {
  const link = r.link ?? undefined;
  const id = /\/rfqs\/(\d+)\/take-and-reply$/.exec(r.primary_action?.path ?? '')?.[1];
  return link && id && /[?&]kind=rfq\b/.test(link) ? `/orders?tab=rfqs&id=${id}` : link;
}

export function TodayView() {
  const router = useRouter();
  const client = useQueryClient();
  const undo = useUndoQueue();
  const [detailed, setDetailed] = useState(false);
  const [addr, setAddr] = useState<{
    id: string;
    message?: string;
    hint?: { email?: string; email_source?: string } | null;
    suggestion?: { email?: string; email_source?: string } | null;
  } | null>(null);
  const [armed, setArmed] = useState<string | null>(null);
  const [poEmail, setPoEmail] = useState<{ row: Row; poId: string } | null>(null);
  const [gone, setGone] = useState<Set<string>>(() => new Set());

  const day = useQuery({
    queryKey: ['today', 'my-day'],
    queryFn: () => fetchMyDay<Row, MyDay>(client),
    // While the server is still scanning, ask again every few seconds so the list appears by itself.
    refetchInterval: (q) => (q.state.data?.scanning ? 3_000 : 60_000),
    refetchOnMount: 'always',
    retry: false,
  });
  const brief = useQuery({
    queryKey: ['today', 'brief'],
    queryFn: async (): Promise<Brief | null> => {
      const res = await authFetch('/api/v1/brief', { cache: 'no-store' }).catch(() => null);
      return res?.ok ? ((await res.json()) as Brief) : null;
    },
    staleTime: 5 * 60_000,
    retry: false,
  });

  // An email waiting for a person's OK: find it by the id in the row's button, so the row can say who it goes to and what it says.
  const inbox = useInbox();
  const draftOf = (r: Row) => {
    const id = /\/assistant\/actions\/([^/?]+)/.exec(r.primary_action?.path ?? '')?.[1] ?? r.id;
    return inbox.items.find((i) => i.source === 'drafts' && i.draft && (i.draft.id === id || i.draft.id === r.id))?.draft?.email;
  };

  /** What a take-and-reply answered: a draft to look at, or a box to add the customer's address. Nothing was sent either way. */
  function reportTake(path: string, out: { needs_address?: boolean; message?: string; action_id?: string | number } | null) {
    if (out?.needs_address) {
      const id = /\/rfqs\/([^/]+)\/take-and-reply$/.exec(path)?.[1];
      if (id) {
        setAddr({ id, message: out.message });
        return;
      }
      toast.warning('It is yours, but there is no customer address', { description: out.message });
      return;
    }
    toast.success('It is yours, and the reply is drafted', {
      description: 'It waits for your OK. Nothing was sent.',
      action: {
        label: 'Look at the draft',
        onClick: () =>
          router.push(
            out?.action_id != null
              ? `/inbox?show=approvals&item=${encodeURIComponent(`drafts:${out.action_id}`)}`
              : '/inbox?show=approvals',
          ),
      },
    });
  }

  /** The address is saved by the dialog; this asks again for the reply. */
  async function draftAfterAddress() {
    if (!addr) return;
    const path = `/api/v1/rfqs/${encodeURIComponent(addr.id)}/take-and-reply`;
    const res = await authFetch(path, { method: 'POST' }).catch(() => null);
    const out = (await res?.json().catch(() => null)) as {
      needs_address?: boolean;
      message?: string;
      action_id?: string | number;
      detail?: unknown;
    } | null;
    if (!res?.ok)
      return toast.error('The reply was not drafted', { description: typeof out?.detail === 'string' ? out.detail : undefined });
    setAddr(null);
    reportTake(path, out);
    void client.invalidateQueries({ queryKey: ['today'] });
    void client.invalidateQueries({ queryKey: ['inbox'] });
  }

  function run(row: Row, a: Action) {
    if (a.method === 'LINK') return router.push(a.path);
    // A change is shown as done at once, with a few seconds to undo, then sent.
    setGone((g) => new Set(g).add(row.id));
    const mail = draftOf(row);
    undo(`${a.label}${mail?.to ? ` to ${mail.to}` : ''}: ${row.sentence}`, {
      dropOnLeave: /send/i.test(a.label),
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
        // Approve and send: the order is approved but the email failed. Say so plainly; the row comes back as "Approved, not sent".
        if (/\/purchase-orders\/\d+\/send$/.test(a.path)) {
          const out = (await res.json().catch(() => null)) as { outcome?: string; message?: string; already_sent?: boolean } | null;
          if (out?.already_sent) toast('Already sent', { description: out.message });
          else if (out?.outcome === 'not_sent') toast.warning('Approved, but not sent', { description: out.message });
        }
        // Take it and reply: say what was made, and offer the draft right away. It is waiting for approval; nothing was sent.
        if (a.path.endsWith('/take-and-reply')) {
          const out = (await res.json().catch(() => null)) as {
            drafted?: boolean;
            needs_address?: boolean;
            message?: string;
            action_id?: string | number;
          } | null;
          reportTake(a.path, out);
        }
        void client.invalidateQueries({ queryKey: ['today'] });
        void client.invalidateQueries({ queryKey: ['inbox'] });
      },
      onUndo: () =>
        setGone((g) => {
          const n = new Set(g);
          n.delete(row.id);
          return n;
        }),
      onError: (e) => {
        setGone((g) => {
          const n = new Set(g);
          n.delete(row.id);
          return n;
        });
        toast.error('That didn’t go through', { description: e instanceof Error ? e.message : undefined });
      },
    });
  }

  function dismissAll(list: Row[]) {
    setGone((g) => new Set([...g, ...list.map((r) => r.id)]));
    const back = () => setGone((g) => new Set([...g].filter((id) => !list.some((r) => r.id === id))));
    undo(`Marking ${list.length} older notices handled`, {
      commit: async (keepalive) => {
        for (const r of list) {
          const a = r.primary_action!;
          const res = await authFetch(a.path, {
            method: a.method,
            headers: a.body ? { 'Content-Type': 'application/json' } : undefined,
            body: a.body ? JSON.stringify(a.body) : undefined,
            keepalive,
          });
          if (!res.ok) throw new Error(`That didn’t work (${res.status}).`);
        }
        void client.invalidateQueries({ queryKey: ['today'] });
        void client.invalidateQueries({ queryKey: ['inbox'] });
      },
      onUndo: back,
      onError: (e) => {
        back();
        toast.error('That didn’t go through', { description: e instanceof Error ? e.message : undefined });
      },
    });
  }

  if (day.isPending) return <RowsSkeleton rows={6} />;
  // An older server has no "my day" list: show the detailed view so nothing is lost.
  if (!day.data || detailed) {
    return (
      <div className="grid min-w-0 gap-3">
        {day.data && (
          <button
            type="button"
            className="justify-self-start text-xs text-muted-foreground underline-offset-2 hover:text-foreground hover:underline"
            onClick={() => setDetailed(false)}
          >
            Back to my day
          </button>
        )}
        <InboxView />
      </div>
    );
  }
  const visible = day.data.items.filter((r) => !gone.has(r.id));
  // Safety net: identical sentences show once with a count.
  const seen = new Map<string, number>();
  const unique: Row[] = [];
  const calm = (r: Row) => r.severity === 'low';
  for (const r of visible) {
    const n = seen.get(r.sentence) ?? 0;
    seen.set(r.sentence, n + 1);
    if (n === 0) unique.push(r);
  }
  unique.sort((a, b) => Number(calm(a)) - Number(calm(b)));
  const times = (r: Row) => seen.get(r.sentence) ?? 1;
  // Old "for your information" lines that only need to be marked handled go in one row.
  const days = (r: Row) => Number(/(\d+)\s*day/i.exec(r.age ?? '')?.[1] ?? 0);
  const isNotice = (r: Row) => r.primary_action?.label === 'Mark handled' && r.severity !== 'high' && days(r) >= 7;
  const notices = unique.filter(isNotice);
  const afterNotices = notices.length >= 3 ? unique.filter((r) => !isNotice(r)) : unique;
  // Suggested rows for the Open RFQs board are paperwork, not decisions: they sit in one fold below the list.
  const isBoardDraft = (r: Row) => /to the Open RFQs board/i.test(r.sentence) && r.severity !== 'high';
  const boardDrafts = afterNotices.filter(isBoardDraft);
  const foldBoard = boardDrafts.length >= 2;
  const rows = foldBoard ? afterNotices.filter((r) => !isBoardDraft(r)) : afterNotices;
  const grouped = notices.length >= 3 ? notices : [];
  const decisions = day.data.need_action ?? rows.filter((r) => !calm(r)).length;
  const reasonOf = (r: Row) => {
    const why = (r.reason ?? '').replace(/\s*\([^)]*\)/g, '').trim();
    const po =
      r.kind === 'approval' ? [r.vendor, r.line_summary, r.amount != null && r.amount !== '' ? money(r.amount, r.currency) : ''] : [];
    const rawAge = r.age ? (/^\d+\s*(day|hour|minute|week)/i.test(r.age) ? `${r.age} old` : r.age) : '';
    const age = rawAge && (/\b\d+\s*(day|hour|minute|week)s?\b/i.test(why) || /\bold\b/i.test(why)) ? '' : rawAge;
    return [/^an alert for you$/i.test(why) ? '' : why, ...po, age].filter(Boolean).join(' · ');
  };
  return (
    <div className="grid min-w-0 gap-4">
      {poEmail && (
        <PoEmailDialog
          vendor={poEmail.row.vendor}
          why={poEmail.row.confirm_needed?.why}
          onClose={() => setPoEmail(null)}
          onSend={async (to) => {
            const { row, poId } = poEmail;
            const res = await authFetch(`/api/v1/purchase-orders/${poId}/send`, {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ approve_and_send: true, to }),
            }).catch(() => null);
            const out = (await res?.json().catch(() => null)) as {
              detail?: unknown;
              message?: string;
              outcome?: string;
              already_sent?: boolean;
            } | null;
            if (!res?.ok) return typeof out?.detail === 'string' ? out.detail : 'That did not go through. Nothing was sent.';
            setPoEmail(null);
            setGone((g) => new Set(g).add(row.id));
            toast.success(out?.outcome === 'sent' || out?.outcome === 'sending' ? 'Approved and sent' : 'Approved', {
              description: out?.message,
            });
            void client.invalidateQueries({ queryKey: ['today'] });
            return null;
          }}
        />
      )}
      {addr && (
        <RfqAddressDialog
          rfqId={addr.id}
          message={addr.message}
          hint={addr.hint}
          suggestion={addr.suggestion}
          onClose={() => setAddr(null)}
          onSaved={() => void draftAfterAddress()}
        />
      )}
      {brief.data && brief.data.headline && brief.data.items.length > 0 && (
        <details className="rounded-lg border bg-card px-3 py-2 text-[13px] max-sm:order-2" aria-label="Morning summary">
          <summary className="cursor-pointer font-medium text-muted-foreground hover:text-foreground">
            Morning summary ({brief.data.items.length} highlight{brief.data.items.length === 1 ? '' : 's'})
          </summary>
          <ul className="mt-2 grid gap-1 text-[13px] text-muted-foreground">
            {brief.data.items.slice(0, 5).map((i, n) => (
              <li key={n}>
                {i.link ? (
                  <Link href={i.link} className="underline-offset-2 hover:underline">
                    {i.sentence}
                  </Link>
                ) : (
                  i.sentence
                )}
              </li>
            ))}
          </ul>
        </details>
      )}

      {/* The count is said once, in the header; no second line repeats it. */}
      <div className="max-sm:order-2">
        <BallCard compact />
        {day.data.time_saved?.text && <p className="pt-2 text-xs text-muted-foreground">{day.data.time_saved.text}</p>}
      </div>
      {(day.data.stale || day.data.scanning) && rows.length > 0 && (
        <p className="justify-self-start rounded-full border px-2.5 py-0.5 text-xs text-muted-foreground" role="status">
          Updating…
        </p>
      )}
      {rows.length === 0 && grouped.length === 0 && day.data.scanning ? (
        <div className="grid justify-items-center gap-3 rounded-lg border bg-card px-4 py-6 text-center">
          <p className="text-sm text-muted-foreground">Checking what needs you… This can take a minute.</p>
          <Button size="sm" variant="outline" onClick={() => void day.refetch()}>
            Check again
          </Button>
        </div>
      ) : rows.length === 0 && grouped.length === 0 ? (
        <div className="grid justify-items-center gap-3 rounded-lg border bg-card px-4 py-6 text-center">
          <p className="text-sm text-muted-foreground">Nothing is waiting on you. A good time to start something:</p>
          <div className="flex flex-wrap justify-center gap-2">
            <Link href="/orders?tab=rfqs&new=true" className="rounded-md border px-3 py-1.5 text-sm font-medium hover:bg-muted">
              Log a quote request
            </Link>
            <Link href="/jobs" className="rounded-md border px-3 py-1.5 text-sm font-medium hover:bg-muted">
              Open the jobs
            </Link>
          </div>
        </div>
      ) : (
        <ul className="grid divide-y rounded-lg border bg-card" aria-label="Waiting on you">
          {rows.map((r) => (
            <li key={r.id} className="flex flex-wrap items-center gap-x-3 gap-y-1.5 px-3 py-2.5">
              <span className={cn('size-2 shrink-0 rounded-full', r.severity === 'high' ? 'bg-bad' : 'bg-border')} aria-hidden />
              <div className="grid min-w-0 flex-1 gap-0.5 max-[400px]:basis-full">
                {r.link ? (
                  <Link href={rowLink(r)!} className="text-[13px] font-medium hover:underline underline-offset-2">
                    {r.sentence.charAt(0).toUpperCase() + r.sentence.slice(1)}
                    {times(r) > 1 && <span className="ml-1.5 font-normal text-muted-foreground">×{times(r)}</span>}
                  </Link>
                ) : (
                  <span className="text-[13px] font-medium">
                    {r.sentence.charAt(0).toUpperCase() + r.sentence.slice(1)}
                    {times(r) > 1 && <span className="ml-1.5 font-normal text-muted-foreground">×{times(r)}</span>}
                  </span>
                )}
                <span className="text-xs text-muted-foreground">{reasonOf(r)}</span>
                {(() => {
                  // The facts that used to crowd the button: who it goes to, how much, and where. One quiet line under the title.
                  if (!r.vendor || !(r.approved_not_sent || (r.kind === 'approval' && r.amount != null && r.amount !== ''))) return null;
                  const bits = [
                    `To ${r.vendor}`,
                    r.approved_not_sent ? null : money(r.amount, r.currency),
                    r.email ? `→ ${r.email}` : null,
                  ].filter(Boolean);
                  return <span className="text-xs font-medium text-foreground">{bits.join(' · ')}</span>;
                })()}
                {(r.also?.length ?? 0) > 0 && (
                  <span className="text-xs text-muted-foreground">
                    Also:{' '}
                    {r
                      .also!.map((a) => (typeof a === 'string' ? a : (a.sentence ?? '')))
                      .filter(Boolean)
                      .join(' · ')}
                  </span>
                )}
                {(() => {
                  const mail = draftOf(r);
                  if (!mail) return null;
                  // The first real sentence: skip a greeting line such as "Hello Helen," and show about 100 characters of what follows.
                  const lines = (mail.body ?? '')
                    .split(/\r?\n/)
                    .map((l) => l.trim())
                    .filter(Boolean);
                  const greeting = /^(hi|hello|dear|good (morning|afternoon|evening))\b[^.!?]{0,40}[,:]?$/i;
                  const first = (lines.length > 1 && greeting.test(lines[0]) ? lines[1] : lines[0]) ?? '';
                  return (
                    <details className="text-xs text-muted-foreground">
                      <summary className="cursor-pointer">
                        To {mail.to || 'nobody yet'}
                        {mail.delivery_note ? ` (${mail.delivery_note})` : ''}
                        {first ? `: ${first.length > 100 ? `${first.slice(0, 100)}…` : first}` : ''}
                      </summary>
                      <p className="mt-1 font-medium text-foreground">{mail.subject}</p>
                      <pre className="mt-1 max-h-48 overflow-auto rounded bg-muted/50 p-2 font-sans whitespace-pre-wrap">{mail.body}</pre>
                      <p className="mt-1">Nothing is sent until you press the button and the few seconds to undo pass.</p>
                    </details>
                  );
                })()}
              </div>
              {r.primary_action &&
                (/send/i.test(r.primary_action.label) && !r.approved_not_sent && armed === r.id ? (
                  <div className="flex items-center gap-1.5">
                    <Button
                      size="sm"
                      variant="default"
                      onClick={() => {
                        setArmed(null);
                        run(r, r.primary_action!);
                      }}
                    >
                      Confirm send
                    </Button>
                    <Button size="sm" variant="ghost" onClick={() => setArmed(null)}>
                      <T>Cancel</T>
                    </Button>
                  </div>
                ) : (
                  <Button
                    size="sm"
                    variant="default"
                    onClick={() => {
                      const takeId = /\/rfqs\/([^/]+)\/take-and-reply$/.exec(r.primary_action!.path)?.[1];
                      if (takeId && r.needs_address) {
                        setAddr({ id: takeId, hint: r.address_hint, suggestion: r.address_suggestion });
                        return;
                      }
                      // A purchase order that is ready: one call approves it and sends it. The row shows the facts, so it is one click,
                      // unless the server says to ask first (no price, no email, the customer-PO rule, a big amount).
                      const poId = r.kind === 'approval' ? /^approval:po:(\d+)$/.exec(r.id)?.[1] : undefined;
                      if (poId && r.confirm_needed) {
                        const go = {
                          label: 'Approve and send',
                          method: 'POST',
                          path: `/api/v1/purchase-orders/${poId}/send`,
                          body: { approve_and_send: true, ...(r.email ? { to: r.email } : {}) },
                        };
                        if (!r.confirm_needed.required) return run(r, go);
                        // No address on file: ask for it here; the server saves it to the vendor list and sends in the same call.
                        if (!r.email) return setPoEmail({ row: r, poId });
                        void ask(`Approve and send PO${r.vendor ? ` to ${r.vendor}` : ''}? ${r.confirm_needed.why ?? ''}`.trim(), {
                          yes: 'Approve and send',
                          no: 'Not yet',
                        }).then((yes) => yes && run(r, go));
                        return;
                      }
                      // Approved already, only the send is left: the row names the vendor and address, so it is one click (with Undo).
                      if (r.approved_not_sent) return run(r, r.primary_action!);
                      // Anything that sends an email asks once more, so one stray click cannot send it.
                      if (/send/i.test(r.primary_action!.label)) return setArmed(r.id);
                      // The row already shows vendor, lines and total, so one click is an informed click. Without a price the person is asked first.
                      if (r.kind === 'approval' && (r.amount == null || r.amount === '' || Number(r.amount) === 0)) {
                        void ask(`${r.primary_action!.label}${r.vendor ? ` to ${r.vendor}` : ''}? It has no price yet.`, {
                          yes: r.primary_action!.label,
                          no: 'Not yet',
                        }).then((yes) => yes && run(r, r.primary_action!));
                        return;
                      }
                      run(r, r.primary_action!);
                    }}
                  >
                    {r.kind === 'approval' && r.confirm_needed && !r.approved_not_sent ? 'Approve and send' : r.primary_action.label}
                  </Button>
                ))}
              {(r.other_actions?.length ?? 0) > 0 || r.link ? (
                <DropdownMenu>
                  <DropdownMenuTrigger
                    aria-label="More for this line"
                    className="grid size-8 place-items-center rounded-md text-muted-foreground outline-none hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring"
                  >
                    <MoreHorizontal className="size-4" />
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="end">
                    {r.link && <DropdownMenuItem onClick={() => router.push(r.link!)}>Open it</DropdownMenuItem>}
                    {(r.other_actions ?? []).map((a) => (
                      <DropdownMenuItem key={a.label} onClick={() => run(r, a)}>
                        {a.label}
                      </DropdownMenuItem>
                    ))}
                  </DropdownMenuContent>
                </DropdownMenu>
              ) : null}
            </li>
          ))}
          {grouped.length > 0 && (
            <li className="flex flex-wrap items-center gap-x-3 gap-y-1.5 px-3 py-2.5">
              <span className="size-2 shrink-0 rounded-full bg-border" aria-hidden />
              <div className="grid min-w-0 flex-1 gap-0.5">
                <span className="text-[13px] font-medium">{grouped.length} older notices</span>
                <span className="text-xs text-muted-foreground">Nothing to decide, 7 days old or more</span>
              </div>
              <Button size="sm" variant="outline" onClick={() => dismissAll(grouped)}>
                Dismiss all
              </Button>
            </li>
          )}
        </ul>
      )}
      {foldBoard && (
        <details className="rounded-lg border bg-card" aria-label="Board updates">
          <summary className="cursor-pointer px-3 py-2 text-[13px] text-muted-foreground hover:text-foreground">
            Board updates ({boardDrafts.length}): rows ready to add to the Open RFQs board
          </summary>
          <ul className="grid divide-y border-t">
            {boardDrafts.map((r) => (
              <li key={r.id} className="px-3 py-2 text-[13px]">
                {r.link ? (
                  <Link href={r.link} className="underline-offset-2 hover:underline">
                    {r.sentence.charAt(0).toUpperCase() + r.sentence.slice(1)}
                  </Link>
                ) : (
                  r.sentence
                )}
              </li>
            ))}
          </ul>
        </details>
      )}
      <button
        type="button"
        className="justify-self-start text-xs text-muted-foreground underline-offset-2 hover:text-foreground hover:underline"
        onClick={() => setDetailed(true)}
      >
        Show the detailed view with filters
      </button>
    </div>
  );
}

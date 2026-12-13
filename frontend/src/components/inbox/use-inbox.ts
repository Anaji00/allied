'use client';

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useAuth } from '@/context/AuthContext';
import { authFetch } from '@/lib/api';
import { api, ApiError, ok } from '@/lib/api/client';
import { dateTime, kindWord, money, plain, words } from '@/lib/format';
import type { Role } from '@/lib/nav';

// The Inbox merges five queues that used to live on separate pages: my alerts,
// problems on orders (exceptions), AI results waiting for approval, messages the
// automations drafted for me to send, and monday.com board changes that failed.
// Design reviews arrive as alerts.

export type Severity = 'critical' | 'warning' | 'info';
export type Group = 'approvals' | 'problems' | 'schedule';
export type Source = 'alerts' | 'problems' | 'ai' | 'drafts' | 'monday';

export type InboxAction = {
  id: string;
  label: string;
  /** Shown in the toast: "Approved: …". */
  verb: string;
  primary?: boolean;
  hotkey?: 'a' | 'r' | 'x' | 'h';
  minRole: Role;
  /** Sent after the undo window; `keepalive` when the tab is closing. */
  commit?: (keepalive: boolean) => Promise<unknown>;
  href?: string;
};

export type InboxItem = {
  key: string;
  /** The daily summary and personal brief: kept out of the main list until asked for. */
  quiet?: boolean;
  source: Source;
  group: Group;
  severity: Severity;
  kind: string;
  title: string;
  meta: string;
  at: string | null;
  body?: string;
  facts: [string, string][];
  actions: InboxAction[];
  /** Problems can be explained in plain words by the AI. */
  explainId?: string;
  /** AI results: what the model produced, for the reviewer to check. */
  output?: unknown;
  /** The AI tool behind an approval, so its result renders in its own shape. */
  feature?: string;
  /** Drafts: what would go out, why it was drafted, and its kind (for deciding a whole kind at once). */
  draft?: {
    id: string;
    version?: string | null;
    kind: string;
    email?: { to?: string; subject?: string; body?: string; delivery_note?: string };
    why: string[];
    /** What goes with the email: the purchase order PDF first, then the design files. */
    attachments?: { name: string; size?: number | null }[];
    /** A suggested row for the Open RFQs board, edited and added from the detail panel. */
    row?: { item_name: string; customer: string; status: string; notes: string };
    /** What the email is about, so the writing tools can add the order status or ask for what is missing. */
    related?: { job?: string; rfqId?: string; audience?: string };
  };
};

type Alert = {
  id: number;
  kind: string;
  severity: string;
  title: string;
  body?: string | null;
  link?: string | null;
  recipients?: string[] | null;
  created_at?: string | null;
};
type Problem = {
  exception_id: string;
  exception_type: string;
  type_word?: string | null;
  severity: string;
  title: string;
  description: string;
  reference_id: string;
  vendor_or_customer: string;
  variance_amount?: number | null;
  created_at?: string | null;
  available_actions?: { action: string; label: string }[];
};
type Suggestion = {
  id: number;
  feature: string;
  title: string;
  reference?: string | null;
  provider?: string | null;
  model?: string | null;
  confidence?: number | null;
  output?: unknown;
  created_at?: string | null;
  created_by?: string | null;
};
/** A message or change an automation drafted for this person to send or cancel. */
type Draft = {
  id: string;
  tool: string;
  summary: string;
  kind?: string | null;
  args?: Record<string, unknown> | null;
  why?: string[] | null;
  delivery_note?: string | null;
  created_at?: string | null;
  version?: string | null;
};
type MondayEvent = {
  id: number;
  status: string;
  action?: string | null;
  label?: string | null;
  item_id?: string | number | null;
  item_name?: string | null;
  attempts?: number | null;
  last_error?: string | null;
  received_at?: string | null;
  next_attempt_at?: string | null;
};

/** A write sent with the session token; keepalive lets it finish as the tab closes. */
async function post(path: string, body?: unknown, keepalive = false) {
  const res = await authFetch(`/api/v1${path}`, {
    method: 'POST',
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
    keepalive,
  });
  if (!res.ok) {
    const detail = await res
      .json()
      .then((j) => j?.detail)
      .catch(() => null);
    throw new ApiError(res.status, typeof detail === 'string' ? detail : `Request failed (${res.status}).`);
  }
  return res.json().catch(() => null);
}

const SCHEDULE_KINDS = /^(milestone_|project_|shipment_)/;
const REVIEW_KINDS = new Set(['review_waiting', 'submission_ready']);

function fromAlert(a: Alert, everyone: boolean): InboxItem {
  const severity: Severity = a.severity === 'critical' ? 'critical' : a.severity === 'warning' ? 'warning' : 'info';
  const actions: InboxAction[] = [
    {
      id: 'handled',
      label: 'Mark handled',
      verb: 'Handled',
      primary: true,
      minRole: 'VIEWER',
      commit: (keepalive) => post(`/alerts/${a.id}/acknowledge`, undefined, keepalive),
    },
  ];
  // One tap puts it away until tomorrow; it comes back by itself.
  actions.push({
    id: 'snooze',
    label: 'Snooze a day',
    verb: 'Snoozed until tomorrow',
    hotkey: 'h',
    minRole: 'VIEWER',
    commit: (keepalive) => post(`/alerts/${a.id}/snooze`, { hours: 24 }, keepalive),
  });
  if (a.link) actions.push({ id: 'open', label: 'Open', verb: 'Opened', minRole: 'VIEWER', href: a.link });
  const facts: [string, string][] = [['Sent', dateTime(a.created_at)]];
  if (everyone && a.recipients?.length) facts.push(['To', a.recipients.join(', ')]);
  return {
    key: `alerts:${a.id}`,
    quiet: a.kind === 'daily_summary' || a.kind === 'personal_brief',
    source: 'alerts',
    group: REVIEW_KINDS.has(a.kind) ? 'approvals' : SCHEDULE_KINDS.test(a.kind) ? 'schedule' : 'problems',
    severity,
    kind: REVIEW_KINDS.has(a.kind) ? 'Review' : kindWord(a.kind),
    title: a.title,
    meta: plain((a.body || '').split('\n')[0]),
    at: a.created_at ?? null,
    body: a.body ?? undefined,
    facts,
    actions,
  };
}

/** The monday event a stuck-event problem is about, as `MONDAY-EVT-<id>`. */
const eventRef = (id: number) => `MONDAY-EVT-${id}`;

const RETIRED_ACTIONS = new Set(['OVERRIDE_PRICE_CHECK', 'DISPATCH_URGENT_RFQ']);

/** The server words some buttons in accounting shorthand; say them the way people do. */
const PLAIN: [RegExp, string][] = [
  [/reviewed and handled with AP/i, 'Mark as handled'],
  [/accept surcharge.*AP/i, 'Accept the extra charge'],
  [/map sku to/i, 'Match the part to the catalogue'],
];
const plainLabel = (label: string) => PLAIN.find(([re]) => re.test(label))?.[1] ?? label;

function fromProblem(p: Problem, event?: MondayEvent): InboxItem {
  const severity: Severity = p.severity === 'CRITICAL' ? 'critical' : p.severity === 'LOW' ? 'info' : 'warning';
  // Vendor repricing was removed; older problems may still list its actions,
  // which the server now ignores, so they don't become buttons.
  const listed = (p.available_actions ?? []).filter((a) => !RETIRED_ACTIONS.has(a.action));
  const actions: InboxAction[] = listed.map((a, i) => ({
    id: a.action,
    label: plainLabel(a.label),
    verb: a.action === 'REPLAY_MONDAY_EVENT' ? 'Replayed' : 'Done',
    primary: i === 0,
    minRole: 'OPERATOR',
    commit: (keepalive) =>
      post(
        `/exceptions/${encodeURIComponent(p.exception_id)}/resolve`,
        { action_type: a.action, resolution_notes: `Resolved from the Inbox (${a.action})` },
        keepalive,
      ),
  }));
  if (!listed.some((a) => a.action === 'MANUALLY_RESOLVED')) {
    actions.push({
      id: 'MANUALLY_RESOLVED',
      label: 'Fixed outside the system',
      verb: 'Resolved',
      primary: actions.length === 0,
      minRole: 'OPERATOR',
      commit: (keepalive) =>
        post(
          `/exceptions/${encodeURIComponent(p.exception_id)}/resolve`,
          { action_type: 'MANUALLY_RESOLVED', resolution_notes: 'Fixed outside the system (from the Inbox)' },
          keepalive,
        ),
    });
  }
  const facts: [string, string][] = [
    ['Reference', p.reference_id],
    ['Who', p.vendor_or_customer],
  ];
  if (p.variance_amount) facts.push(['Difference', money(p.variance_amount)]);
  if (event) {
    facts.push(['Change', event.label || words(event.action)], ['Tries', String(event.attempts ?? 0)]);
    actions.push({ id: 'log', label: 'Event log', verb: 'Opened', minRole: 'VIEWER', href: '/health?tab=monday' });
  }
  facts.push(['Raised', dateTime(p.created_at)]);
  return {
    key: `problems:${p.exception_id}`,
    source: 'problems',
    group: 'problems',
    severity,
    kind: p.type_word || kindWord(p.exception_type),
    title: p.title,
    meta: `${p.vendor_or_customer} · ${p.reference_id}`,
    at: p.created_at ?? null,
    body: p.description,
    facts,
    actions,
    explainId: p.exception_id,
  };
}

function fromSuggestion(s: Suggestion): InboxItem {
  const confidence = s.confidence == null ? null : Math.round(s.confidence * (s.confidence <= 1 ? 100 : 1));
  const review = (approve: boolean) => (keepalive: boolean) =>
    post(`/ai/suggestions/${s.id}/review`, { approve, note: approve ? 'Approved from the Inbox' : 'Rejected from the Inbox' }, keepalive);
  const facts: [string, string][] = [['Tool', words(s.feature)]];
  if (confidence != null) facts.push(['Confidence', `${confidence}%`]);
  if (s.reference) facts.push(['Reference', s.reference]);
  if (s.provider) facts.push(['Engine', [s.provider, s.model].filter(Boolean).join(' · ')]);
  if (s.created_by) facts.push(['Asked by', s.created_by]);
  return {
    key: `ai:${s.id}`,
    source: 'ai',
    group: 'approvals',
    severity: 'info',
    kind: `AI · ${words(s.feature)}`,
    title: s.title,
    meta: [confidence != null ? `${confidence}% sure` : '', s.reference || ''].filter(Boolean).join(' · '),
    at: s.created_at ?? null,
    facts,
    output: s.output,
    feature: s.feature,
    actions: [
      { id: 'approve', label: 'Approve', verb: 'Approved', primary: true, hotkey: 'a', minRole: 'OPERATOR', commit: review(true) },
      { id: 'reject', label: 'Reject', verb: 'Rejected', hotkey: 'r', minRole: 'OPERATOR', commit: review(false) },
    ],
  };
}

/** What each kind of draft is called in the list. */
export const DRAFT_KIND: Record<string, string> = {
  vendor_follow_up: 'Vendor follow-up',
  vendor_reply_update: 'Vendor reply',
  quote_follow_up: 'Quote follow-up',
  rfq_ack: 'RFQ received',
  rfq_price_ask: 'Price request',
  rfq_vendor_chase: 'Vendor price chase',
  recipe: 'Your rule',
  customer_reply: 'Customer reply',
  monday_row: 'Board row',
  vendor_po: 'Purchase order to vendor',
};

/** The decide endpoint answers 200 even when the step itself failed; that must not read as done. */
async function decideDraft(id: string, confirm: boolean, keepalive: boolean, version?: string | null) {
  const res = (await post(`/assistant/actions/${encodeURIComponent(id)}`, { confirm, ...(version ? { version } : {}) }, keepalive)) as {
    status?: string;
    result?: { error?: string };
  } | null;
  if (res?.status === 'FAILED') throw new Error(res.result?.error ?? 'It didn’t go through.');
  return res;
}

/** Many drafts at once, 50 to a call. Returns the ids that didn't go through, with why. */
export async function decideDrafts(ids: string[], confirm: boolean, keepalive = false, versions: Record<string, string> = {}) {
  const failed: { id: string; error: string }[] = [];
  for (let i = 0; i < ids.length; i += 50) {
    const res = (await post('/assistant/actions/batch', { ids: ids.slice(i, i + 50), confirm, versions }, keepalive)) as {
      results?: { id: string; status: string; error?: string | null }[];
    } | null;
    for (const r of res?.results ?? [])
      if (r.status === 'FAILED' || r.status === 'SKIPPED') failed.push({ id: r.id, error: r.error || words(r.status) });
  }
  return failed;
}

function fromDraft(d: Draft): InboxItem {
  const args = d.args ?? {};
  const text = (k: string) => (typeof args[k] === 'string' && args[k] ? (args[k] as string) : undefined);
  const kind = d.kind || 'other';
  // A suggested row for the Open RFQs board: it has its own small form instead of a Send button.
  if (kind === 'monday_row' || d.tool === 'add_rfq_to_monday') {
    const row = {
      item_name: text('item_name') ?? '',
      customer: text('customer') ?? '',
      status: text('status') ?? '',
      notes: text('notes') ?? '',
    };
    return {
      key: `drafts:${d.id}`,
      source: 'drafts',
      group: 'approvals',
      severity: 'info',
      kind: DRAFT_KIND.monday_row,
      title: 'Add to the Open RFQs board',
      meta: row.item_name,
      at: d.created_at ?? null,
      facts: [['Drafted', dateTime(d.created_at)]],
      draft: { id: d.id, version: d.version, kind: 'monday_row', why: d.why ?? [], row },
      actions: [],
    };
  }
  // A vendor's answer updates the order in the app (never monday); everything else is an email.
  const update = d.tool === 'update_vendor_job';
  const email = update
    ? undefined
    : { to: text('to'), subject: text('subject'), body: text('body'), delivery_note: d.delivery_note ?? text('delivery_note') };
  const facts: [string, string][] = [];
  if (email?.to) facts.push(['To', email.to]);
  if (email?.subject) facts.push(['Subject', email.subject]);
  if (update) {
    if (text('promised_on')) facts.push(['New ship date', text('promised_on')!]);
    if (text('shipped_on')) facts.push(['Shipped', text('shipped_on')!]);
    if (text('note')) facts.push(['Note', text('note')!]);
  }
  facts.push(['Drafted', dateTime(d.created_at)]);
  return {
    key: `drafts:${d.id}`,
    source: 'drafts',
    group: 'approvals',
    severity: 'info',
    kind: DRAFT_KIND[kind] ?? words(kind),
    title: d.summary,
    meta: email?.to ? `To ${email.to}` : update ? 'Updates the order in the app' : '',
    at: d.created_at ?? null,
    facts,
    draft: {
      id: d.id,
      version: d.version,
      kind,
      email,
      why: d.why ?? [],
      related: {
        job: args._job_id != null && args._job_id !== '' ? String(args._job_id) : undefined,
        rfqId: args._rfq_id != null && args._rfq_id !== '' ? String(args._rfq_id) : undefined,
        audience: typeof args._audience === 'string' ? args._audience : undefined,
      },
      attachments: (Array.isArray(args._attachments) ? (args._attachments as { name?: unknown; size?: unknown }[]) : [])
        .filter((a) => typeof a?.name === 'string')
        .map((a) => ({ name: a.name as string, size: typeof a.size === 'number' ? a.size : null })),
    },
    actions: [
      {
        id: 'send',
        label: update ? 'Update the order' : 'Send it',
        verb: update ? 'Updated' : 'Sent',
        primary: true,
        minRole: 'VIEWER', // the server only lists drafts this person may decide
        commit: (keepalive) => decideDraft(d.id, true, keepalive, d.version),
      },
      {
        id: 'cancel',
        label: 'Cancel it',
        verb: 'Cancelled',
        hotkey: 'x',
        minRole: 'VIEWER',
        commit: (keepalive) => decideDraft(d.id, false, keepalive, d.version),
      },
    ],
  };
}

function fromEvent(e: MondayEvent): InboxItem {
  const item = e.item_name || (e.item_id ? `Item ${e.item_id}` : 'A board item');
  const facts: [string, string][] = [
    ['Change', e.label || words(e.action)],
    ['Item', item],
    ['Tries', String(e.attempts ?? 0)],
    ['Received', dateTime(e.received_at)],
  ];
  return {
    key: `monday:${e.id}`,
    source: 'monday',
    group: 'problems',
    severity: e.status === 'DEAD' ? 'critical' : 'warning',
    kind: 'monday.com',
    title: `“${e.label || words(e.action) || 'Status'}” board change failed`,
    meta: `${item} · ${e.status === 'DEAD' ? 'gave up retrying' : 'will retry'}`,
    at: e.received_at ?? null,
    body: e.last_error ?? undefined,
    facts,
    actions: [
      {
        id: 'replay',
        label: 'Replay',
        verb: 'Replayed',
        primary: true,
        minRole: 'OPERATOR',
        commit: (k) => post(`/webhooks/monday/events/${e.id}/replay`, undefined, k),
      },
      { id: 'log', label: 'Event log', verb: 'Opened', minRole: 'VIEWER', href: '/health?tab=monday' },
    ],
  };
}

const RANK: Record<Severity, number> = { critical: 0, warning: 1, info: 2 };

const POLL = { refetchInterval: 60_000 } as const;

/** Everything waiting on this person, newest first with critical items on top. */
export function useInbox({ everyone = false } = {}) {
  const { isAuthenticated, hasRole } = useAuth();
  const canSeeAll = hasRole('MANAGER');
  const showAll = everyone && canSeeAll;
  const enabled = isAuthenticated;

  const alerts = useQuery({
    queryKey: ['inbox', 'alerts', showAll],
    queryFn: async () =>
      (
        (await ok(api.GET('/api/v1/alerts', { params: { query: { open_only: true, everyone: showAll, limit: 200 } } }))) as {
          items: Alert[];
        }
      ).items,
    enabled,
    ...POLL,
  });
  const problems = useQuery({
    queryKey: ['inbox', 'problems'],
    queryFn: async () => (await ok(api.GET('/api/v1/exceptions', { params: { query: { status_filter: 'OPEN' } } }))) as Problem[],
    enabled,
    ...POLL,
  });
  const ai = useQuery({
    queryKey: ['inbox', 'ai'],
    queryFn: async () =>
      (
        (await ok(api.GET('/api/v1/ai/suggestions', { params: { query: { status: 'SUGGESTED', limit: 100 } } }))) as {
          items: Suggestion[];
        }
      ).items,
    enabled,
    ...POLL,
  });
  const drafts = useQuery({
    queryKey: ['inbox', 'drafts'],
    queryFn: async () =>
      // A chat proposal is confirmed in the chat it came from, within minutes; the Inbox holds the drafts. An email a person
      // drafted from a record or by hand also has kind "assistant", so emails are always kept.
      ((await ok(api.GET('/api/v1/assistant/actions'))) as { actions: Draft[] }).actions.filter(
        (d) => d.kind !== 'assistant' || d.tool === 'send_email',
      ),
    enabled,
    ...POLL,
  });
  const monday = useQuery({
    queryKey: ['inbox', 'monday'],
    queryFn: async () =>
      (
        (await ok(api.GET('/api/v1/webhooks/monday/events', { params: { query: { limit: 200 } } }))) as {
          events: MondayEvent[];
        }
      ).events.filter((e) => e.status === 'FAILED' || e.status === 'DEAD'),
    enabled,
    ...POLL,
  });

  // A stuck monday event also raises a problem; show it once, as the problem,
  // which carries the replay and closes when it is handled.
  const events = new Map((monday.data ?? []).map((e) => [eventRef(e.id), e]));
  const raised = new Set((problems.data ?? []).filter((p) => p.exception_type === 'MONDAY_EVENT_FAILED').map((p) => p.reference_id));
  const items: InboxItem[] = [
    ...(alerts.data ?? []).map((a) => fromAlert(a, showAll)),
    ...(problems.data ?? []).map((p) =>
      fromProblem(p, p.exception_type === 'MONDAY_EVENT_FAILED' ? events.get(p.reference_id) : undefined),
    ),
    ...(ai.data ?? []).map(fromSuggestion),
    ...(drafts.data ?? []).map(fromDraft),
    ...(monday.data ?? []).filter((e) => !raised.has(eventRef(e.id))).map(fromEvent),
  ].sort((x, y) => RANK[x.severity] - RANK[y.severity] || (y.at ?? '').localeCompare(x.at ?? ''));

  const sources = { alerts, problems, ai, drafts, monday };
  const failed = (Object.entries(sources) as [Source, typeof alerts][])
    .filter(([, q]) => q.isError)
    .map(([name, q]) => ({ name, error: q.error }));

  return {
    items,
    isPending: Object.values(sources).some((q) => q.isPending),
    failed,
    canSeeAll,
    refetch: () => Promise.all(Object.values(sources).map((q) => q.refetch())),
  };
}

/** After a decision lands, refresh just the queue it came from. */
export function useRefreshSource() {
  const client = useQueryClient();
  return (source: Source) => {
    // The sidebar badge and the alert groups read the same alerts, so they refresh together.
    void client.invalidateQueries({ queryKey: ['alerts'] });
    return client.invalidateQueries({ queryKey: ['inbox', source] });
  };
}

export async function explainProblem(exceptionId: string) {
  const res = (await ok(api.POST('/api/v1/ai/exceptions/{exception_id}/explain', { params: { path: { exception_id: exceptionId } } }))) as {
    result?: { explanation?: string; suggested_fix?: string };
  };
  return res.result ?? {};
}

export { post as inboxPost };

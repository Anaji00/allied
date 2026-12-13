import { authFetch } from '@/lib/api';

export const STAGES: [string, string][] = [
  ['RFQ', 'Quote request'],
  ['RESEARCH', 'Research'],
  ['ENGINEERING', 'Engineering'],
  ['DESIGN_APPROVED', 'Design approved'],
  ['VENDOR_QUOTE', 'Vendor price in'],
  ['CUSTOMER_QUOTED', 'Customer quoted'],
  ['CUSTOMER_ORDERED', 'Customer ordered'],
  ['PO_ISSUED', 'Purchase order issued'],
  ['SO_CREATED', 'Sales order made'],
  ['SHIPPED', 'Shipped'],
  ['CLOSED', 'Closed'],
];
export const stageLabel = (s: string) => STAGES.find(([k]) => k === s)?.[1] ?? s;

export type Waiting = { what: string; who?: string | null; since?: string | null; action_id?: string | null };
export type JobRow = {
  id: number | string;
  ref: string;
  title: string;
  customer?: string | null;
  stage: string;
  done?: string[];
  waiting?: Waiting[];
  /** One plain line for what the job waits on, such as "Waiting on us: approve the reply". Shown on its own, not inside a stage. */
  waiting_line?: string | null;
  /** The one plain word for where the purchase order is: "Waiting to send", "Purchase order issued", ... */
  po_chip?: string | null;
  ball?: { with?: string | null; owner?: string | null; since?: string | null } | null;
  updated_at?: string | null;
  /** How it ships: a US parcel, a US drop-ship, or a China freight forwarder. Missing: every part is shown. */
  fulfilment_path?: 'US_OFFICE_PARCEL' | 'US_MOUNTAIN_MOVERS' | 'CN_FREIGHT_FORWARDER' | string | null;
};
export type Job = JobRow & {
  /** Vendors this customer's earlier jobs used: a starting point for the Ask-vendors box. No prices. */
  suggested_vendors?: { vendor: string; email?: string | null; why?: string }[];
  /** Up to three plain next steps from the server (ask_vendor, approve_design, approve_po, make_sales_order, ship). */
  /** Warnings only; they block nothing: an expired quote, an order total that differs from the quote, a thin margin. */
  checks?: { key: string; level: 'warn' | 'info'; text: string }[];
  /** One entry per stage, in order, with the date it was reached and, on the first unfinished one, why it is stuck. */
  stages?: {
    stage: string;
    done: boolean;
    entered_at?: string | null;
    by?: string | null;
    blocked_reason?: string | null;
    skipped?: boolean;
    not_recorded?: boolean;
  }[];
  /** `action`, when the server sends one, is the step done in one press: a method, a path and an optional body. */
  /** The steps in the order Allied works, each saying plainly if it is done, ready or locked (staff only). */
  checklist?: ChecklistStep[] | null;
  /** Managers only: a quiet estimate of the typing the app did for this job. */
  time_saved?: { text?: string; minutes_saved?: number } | null;
  next_steps?: {
    key: string;
    text: string;
    action?: { label: string; method: string; path: string; body?: unknown } | null;
    /** Why the button is not offered to this person (for example only a manager approves). */
    locked_reason?: string | null;
  }[];
  /** Which copy of the job was on screen: sent with an approval so a stale one is refused with a plain sentence. */
  version?: string | number | null;
  customer_reference?: string | null;
  rfq?: { id: number; number: string; status?: string } | null;
  research?: { id: number | string; title: string; url?: string; note?: string; at?: string; source?: string }[];
  thread?: { entity: string; id: number | string } | null;
  design?: {
    approved_by?: string | null;
    approved_at?: string | null;
    files?: { id: number | string; name: string; rev?: string; size?: number; at?: string; url?: string }[];
  } | null;
  /** One line per vendor order being made: when it is ready, when it sails, and whether it waits for a deposit. */
  making?: {
    po_number?: string | null;
    vendor?: string | null;
    sentence?: string | null;
    state?: string | null;
    waiting_for_deposit?: boolean;
  }[];
  purchase_orders?: { id: number | string; po_number: string; vendor: string; status: string; pdf_url?: string }[];
  sales_order?: { number?: string | null; customer_reference?: string | null } | null;
  shipments?: Record<string, unknown>[];
  drafts?: { id: string; kind: string; status: string; summary: string }[];
};

/** A plain request to the jobs routes; a missing route (404) or a server fault comes back as null so the screen can say "not available yet". */
/** The server refuses an approval made on an out-of-date copy of the job; this tells that apart from any other refusal. */
export const isStale = (e: unknown) => e instanceof Error && /changed after you opened|refresh it/i.test(e.message);

export async function jobsCall<T>(path: string, method = 'GET', body?: unknown): Promise<T | null> {
  const res = await authFetch(`/api/v1/jobs${path}`, {
    method,
    cache: 'no-store',
    headers: body ? { 'Content-Type': 'application/json' } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  if (method === 'GET' && res.status === 404) return null;
  if (!res.ok) {
    const detail = await res
      .json()
      .then((j) => j?.detail)
      .catch(() => null);
    throw new Error(typeof detail === 'string' ? detail : `That didn’t work (${res.status}).`);
  }
  return (await res.json()) as T;
}

/** A protected file (a PDF) fetched with the sign-in and saved under the server's name. */
export async function downloadBlob(path: string, fallbackName: string) {
  const res = await authFetch(path, { cache: 'no-store' });
  if (!res.ok) {
    const detail = await res
      .json()
      .then((j) => j?.detail)
      .catch(() => null);
    throw new Error(typeof detail === 'string' ? detail : `Couldn’t download it (${res.status}).`);
  }
  const named = /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(res.headers.get('content-disposition') || '')?.[1];
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement('a');
  a.href = url;
  a.download = named ? decodeURIComponent(named) : fallbackName;
  a.style.display = 'none';
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export type ChecklistAction = {
  po_id?: number | string;
  vendor?: string | null;
  needs_reason?: boolean;
  label: string;
  method: string;
  path?: string;
  body?: Record<string, unknown>;
  needs_input?: string[];
  role?: string;
  note?: string;
};
export type ChecklistStep = {
  key: string;
  label: string;
  state: 'done' | 'ready' | 'locked' | 'skipped';
  why?: string | null;
  action?: ChecklistAction | null;
  ask_a_manager?: { label: string; who: string; text: string } | null;
  override?: ChecklistAction | null;
  /** One per draft purchase order. */
  overrides?: ChecklistAction[] | null;
};

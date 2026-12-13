import { useQuery, useQueryClient } from '@tanstack/react-query';
import { fetchMyDay } from './my-day-fetch';
import { authFetch } from '@/lib/api';
import { ballCall } from '@/components/data/ball';

function safeDecode(raw: string): string {
  try {
    return decodeURIComponent(raw);
  } catch {
    return raw;
  }
}

/** The link a Today line opens, boiled down to the item it is about ("rfq:12", "po:7", "job:J-5"). Links that go to a whole page, not one item, give null. */
export function itemKey(link?: string | null): string | null {
  if (!link) return null;
  const m = /[?&]kind=([a-z_]+)&ref=([^&#]+)/.exec(link);
  if (m) return `${m[1] === 'so' ? 'order' : m[1]}:${safeDecode(m[2])}`;
  const j = /^\/jobs\/([^/?#]+)/.exec(link);
  if (j) return `job:${safeDecode(j[1])}`;
  const s = /[?&]shipment=([^&#]+)/.exec(link);
  return s ? `shipment:${safeDecode(s[1])}` : null;
}

/** The key for a "who has the ball" item. */
export function ballKey(b: { item_type: string; item_ref: string }): string {
  return `${b.item_type}:${b.item_ref}`;
}

type WaitingTotals = { open: number; late: number; escalated: number; basis?: string };
export type WaitingItem = {
  item_key: string;
  item_type: string;
  item_ref: string;
  label: string;
  ball_label?: string;
  /** Who has it (a name only). */
  holder: string;
  /** What it is waiting for (the status text). Never joined to the holder. */
  waiting_for?: string;
  days_waiting?: number;
  past_due?: boolean;
  open_link?: string | null;
};
export type WaitingEveryone = {
  open: number;
  /** Waiting many working days. NOT past a promised date. */
  late: number;
  waiting_long?: number;
  past_due?: number;
  items?: WaitingItem[];
  items_total?: number;
  escalated: number;
  by_kind: { kind: string; label: string; count: number; late: number }[];
  by_holder: { name: string; kind: string; count: number; late: number }[];
};
type DayKeys = {
  items?: { open_link?: string | null; link?: string }[];
  waiting_on_others?: WaitingTotals;
  waiting_everyone?: WaitingEveryone;
};

function useMyDayKeys() {
  const client = useQueryClient();
  // Same key and same read as Today's list (my-day-fetch), so the page asks the server once.
  return useQuery({
    queryKey: ['today', 'my-day'],
    queryFn: () => fetchMyDay<never, DayKeys & { items?: never[] }>(client),
    select: (d) => d as DayKeys | null,
    staleTime: 30_000,
    retry: false,
  });
}

/** The Waiting-on-others numbers and breakdowns for every holder, counted once per item, from the same list Today shows (null until the server sends them). */
export function useWaitingEveryone(): WaitingEveryone | null {
  return useMyDayKeys().data?.waiting_everyone ?? null;
}

/** Own-rows totals (older) from the same list Today shows (null until the server sends them). */
export function useWaitingTotals(): WaitingTotals | null {
  return useMyDayKeys().data?.waiting_on_others ?? null;
}

/** What "Needs you" already shows, so the same thing is not shown again on the other tabs. Share the my-day query with Today. */
export function useNeedsYouKeys(): Set<string> {
  const day = useMyDayKeys();
  const keys = new Set<string>();
  for (const r of day.data?.items ?? []) {
    const k = itemKey(r.open_link ?? r.link);
    if (k) keys.add(k);
  }
  return keys;
}

/** What "Waiting on others" shows (the open balls, already without anything in Needs you). */
export function useWaitingKeys(needs: Set<string>): Set<string> {
  const list = useQuery({
    queryKey: ['ball', 'open', 'all'],
    queryFn: () => ballCall<{ item_type: string; item_ref: string }[]>('/open?who=all'),
    retry: false,
  });
  const keys = new Set<string>();
  for (const b of list.data ?? []) {
    const k = ballKey(b);
    if (!needs.has(k)) keys.add(k);
  }
  return keys;
}

import type { QueryClient } from '@tanstack/react-query';
import { authFetch } from '@/lib/api';
import { upgradeAction } from '@/lib/take-and-reply';

type Act = { label: string; method: string; path: string; body?: unknown };
type Body<R> = { items?: R[]; scanning?: boolean };

/**
 * The one read of /my-day for the whole page. Today's list and the little cards that need its numbers share it (same query key),
 * so the server is asked once. While the server is still rebuilding, it keeps the rows already on screen.
 */
export async function fetchMyDay<R extends { primary_action?: Act | null; other_actions?: Act[] }, T extends Body<R>>(
  client: QueryClient,
): Promise<T | null> {
  const res = await authFetch('/api/v1/my-day', { cache: 'no-store' }).catch(() => null);
  if (!res?.ok) return null;
  const body = (await res.json()) as T;
  const before = client.getQueryData<(T & { items: R[] }) | null>(['today', 'my-day']);
  if (body.scanning && (body.items ?? []).length === 0 && before && before.items.length > 0) return { ...before, scanning: true };
  return {
    ...body,
    items: (body.items ?? []).map((r) => ({
      ...r,
      primary_action: upgradeAction(r.primary_action),
      other_actions: r.other_actions?.map((a) => upgradeAction(a)),
    })),
  };
}

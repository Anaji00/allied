'use client';

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useInbox } from '@/components/inbox/use-inbox';
import { authFetch } from '@/lib/api';

/**
 * How many things really need this person: the same number Today shows. Until the server sends it, the old
 * count of waiting items is used so the badge never disappears.
 */
type DayNumbers = {
  need_action?: number;
  scanning?: boolean;
  loading?: boolean;
  ready?: boolean;
  /** Set here, not by the server: the answer is a cold-build placeholder and there is no earlier good one to keep. */
  notReady?: boolean;
  /** The one set of counts every screen agrees on. */
  totals?: {
    need_you?: number;
    waiting_others?: number;
    chase?: number;
    chase_drafted?: number;
    total_open?: number;
    ready?: boolean;
    waiting_with_others?: number;
    waiting_long?: number;
  };
  numbers?: { need_you?: number; waiting_others?: number; late?: number; changed?: number };
} | null;

export function useNeedAction() {
  const waiting = useInbox().items;
  const client = useQueryClient();
  const day = useQuery({
    // The cheap totals-only read of the same build as the list; the list itself is fetched once by Today.
    queryKey: ['today', 'counts'],
    queryFn: async (): Promise<DayNumbers> => {
      const res = await authFetch('/api/v1/me/counts', { cache: 'no-store' }).catch(() => null);
      if (!res?.ok) return null;
      const body = (await res.json()) as NonNullable<DayNumbers>;
      // While the server builds, it sends its last good numbers (else zeros) with ready:false. Zeros then are not a real count:
      // keep the last good one, else show none. An answer that says ready:true is trusted, even when it is all zeros.
      const t = body.totals;
      const ready = body.ready ?? t?.ready;
      const allZero = !t?.need_you && !t?.waiting_others && !t?.total_open;
      const building = ready === false || ((body.scanning || body.loading) && ready == null);
      if (!building || !allZero) return building ? { ...body, scanning: true } : body;
      const before = client.getQueryData<DayNumbers>(['today', 'counts']);
      if (before && !before.notReady) return { ...before, scanning: true };
      return { ...body, scanning: true, notReady: true };
    },
    refetchInterval: (q) => (q.state.data?.scanning || q.state.data?.notReady ? 3_000 : 60_000),
    refetchOnMount: 'always',
    retry: false,
  });
  const critical = waiting.some((i) => i.severity === 'critical');
  // One number for header, badge and tabs: the server's need_you (same as the badge), then the older need_action.
  const notReady = Boolean(day.data?.notReady);
  const needYou = notReady ? undefined : (day.data?.totals?.need_you ?? day.data?.numbers?.need_you ?? day.data?.need_action);
  return {
    needYou,
    waitingOthers: notReady ? undefined : (day.data?.totals?.waiting_others ?? day.data?.numbers?.waiting_others),
    waitingLong: notReady ? undefined : day.data?.totals?.waiting_long,
    waitingWithOthers: notReady ? undefined : day.data?.totals?.waiting_with_others,
    chase: notReady ? undefined : day.data?.totals?.chase,
    // Until the server answers, show nothing rather than an older number that then jumps.
    count: needYou ?? 0,
    critical,
    notReady,
    scanning: Boolean(day.data?.scanning),
    pending: day.isPending,
  };
}

'use client';

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Button } from '@/components/ui/button';
import { authFetch } from '@/lib/api';

type Status = {
  loaded: number;
  from_saved_copy: number;
  last_updated?: string | null;
  stale?: boolean;
  monday_slow?: boolean;
  retry_in_seconds?: number | null;
  message?: string;
};

const clock = (iso?: string | null) => {
  if (!iso) return '';
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
};

/** A calm line over the boards when monday is slow or the app is showing the copy it saved: when it was last updated, and a button to ask again. */
export function BoardsStatus() {
  const client = useQueryClient();
  const q = useQuery({
    queryKey: ['boards', 'status'],
    retry: false,
    // Not faster than a minute: monday is the slow one, and a hidden tab does not ask.
    refetchInterval: 60_000,
    queryFn: async () => {
      const res = await authFetch('/api/v1/boards/status', { cache: 'no-store' }).catch(() => null);
      return res?.ok ? ((await res.json().catch(() => null)) as Status | null) : null;
    },
  });
  const s = q.data;
  if (!s || !s.stale) return null;
  const when = clock(s.last_updated);
  return (
    <div role="status" className="flex flex-wrap items-center gap-2 rounded-lg border border-warn/40 bg-warn-soft/30 px-3 py-2 text-[13px]">
      <span>
        <span className="font-medium">{when ? `Showing the saved copy from ${when}.` : 'Showing the saved copy.'}</span>{' '}
        <span className="text-muted-foreground">{s.message || 'monday is busy; the app will ask again by itself.'}</span>
      </span>
      <Button
        size="xs"
        variant="outline"
        className="ml-auto"
        disabled={q.isFetching}
        onClick={() => {
          void q.refetch();
          void client.invalidateQueries({ queryKey: ['boards'] });
        }}
      >
        Try again now
      </Button>
    </div>
  );
}

'use client';

import { useQuery } from '@tanstack/react-query';
import { useAuth } from '@/context/AuthContext';
import { authFetch } from '@/lib/api';

const SHOWN = ['monday_mirror', 'customer_po_gate', 'today_cache'];
const TITLES: Record<string, string> = {
  customer_po_gate: 'The customer’s PO comes first',
  today_cache: 'Today’s list speed',
};

/** One plain line on the health view: are monday boards being copied into jobs, and when did it last run. Managers only. */
export function MirrorStatus() {
  const { hasRole } = useAuth();
  const q = useQuery({
    enabled: hasRole('MANAGER'),
    queryKey: ['admin', 'health', 'mirror'],
    retry: false,
    staleTime: 60_000,
    queryFn: async (): Promise<{ key: string; text: string; tone?: string; fix?: string }[]> => {
      const res = await authFetch('/api/v1/admin/health', { cache: 'no-store' }).catch(() => null);
      if (!res?.ok) return [];
      const body = (await res.json().catch(() => null)) as { items?: { key: string; text: string; tone?: string; fix?: string }[] } | null;
      return (body?.items ?? []).filter((i) => SHOWN.includes(i.key));
    },
  });
  if (!hasRole('MANAGER') || !q.data || q.data.length === 0) return null;
  const title = (k: string) => TITLES[k] ?? 'Boards copied into jobs';
  return (
    <>
      {q.data.map((i) => (
        <section key={i.key} className="grid gap-1 rounded-lg border bg-card px-4 py-3 text-[13px]" aria-label={title(i.key)}>
          <p className="font-medium">{title(i.key)}</p>
          <p className={i.tone === 'amber' || i.tone === 'red' ? 'text-warn' : 'text-muted-foreground'}>{i.text}</p>
          {i.fix ? <p className="text-muted-foreground">{i.fix}</p> : null}
        </section>
      ))}
    </>
  );
}

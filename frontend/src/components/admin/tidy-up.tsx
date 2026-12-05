'use client';

import Link from 'next/link';
import { useQuery } from '@tanstack/react-query';
import { useAuth } from '@/context/AuthContext';
import { authFetch } from '@/lib/api';

type Sweep = {
  duplicate_orders: { customer_po_number: string; orders: string[] }[];
  duplicate_vendor_jobs: { vendor: string; po_number: string; vendor_job_ids: number[] }[];
  old_open_requests: { number: string; customer: string; status: string; days_old: number }[];
  engineer_workload: { person: string; open_reviews: number; heavy: boolean }[];
  note?: string;
};

const name = (email: string) =>
  email
    .split('@')[0]
    .replace(/[._]/g, ' ')
    .replace(/\b\w/g, (c) => c.toUpperCase());

/** Things that look doubled or forgotten, and who is carrying the most reviews. It only lists; a person decides what to do with each. */
export function TidyUp() {
  const { hasRole } = useAuth();
  const q = useQuery({
    queryKey: ['quality', 'sweep'],
    enabled: hasRole('MANAGER'),
    retry: false,
    queryFn: async () => {
      const res = await authFetch('/api/v1/quality/sweep', { cache: 'no-store' }).catch(() => null);
      return res?.ok ? ((await res.json().catch(() => null)) as Sweep | null) : null;
    },
  });
  if (!hasRole('MANAGER') || !q.data) return null;
  const d = q.data;
  const nothing =
    d.duplicate_orders.length + d.duplicate_vendor_jobs.length + d.old_open_requests.length === 0 &&
    !d.engineer_workload.some((w) => w.heavy);
  return (
    <section className="grid gap-3 rounded-lg border bg-card p-4" aria-label="Tidy up">
      <div>
        <h2 className="text-sm font-semibold">Tidy up</h2>
        <p className="text-xs text-muted-foreground">
          Things that look doubled or forgotten. Nothing here is changed for you; look at each one and decide.
        </p>
      </div>
      {nothing ? (
        <p className="text-[13px] text-muted-foreground">Nothing looks doubled or forgotten right now.</p>
      ) : (
        <div className="grid gap-3 text-[13px]">
          {d.duplicate_orders.length > 0 && (
            <div className="grid gap-1">
              <p className="text-xs font-medium text-muted-foreground">
                The same customer PO on more than one order ({d.duplicate_orders.length})
              </p>
              <ul className="grid divide-y rounded-md border">
                {d.duplicate_orders.map((x) => (
                  <li key={x.customer_po_number} className="flex flex-wrap gap-x-3 px-3 py-1.5">
                    <span className="font-medium">PO {x.customer_po_number}</span>
                    <span className="text-xs text-muted-foreground">orders {x.orders.join(', ')}</span>
                    <Link href="/orders" className="ml-auto text-xs underline underline-offset-2">
                      Open orders
                    </Link>
                  </li>
                ))}
              </ul>
            </div>
          )}
          {d.duplicate_vendor_jobs.length > 0 && (
            <div className="grid gap-1">
              <p className="text-xs font-medium text-muted-foreground">The same vendor order twice ({d.duplicate_vendor_jobs.length})</p>
              <ul className="grid divide-y rounded-md border">
                {d.duplicate_vendor_jobs.map((x) => (
                  <li key={`${x.vendor}-${x.po_number}`} className="flex flex-wrap gap-x-3 px-3 py-1.5">
                    <span className="font-medium">{x.vendor}</span>
                    <span className="text-xs text-muted-foreground">PO {x.po_number}</span>
                    <Link href="/contacts?section=vendors" className="ml-auto text-xs underline underline-offset-2">
                      Open vendor orders
                    </Link>
                  </li>
                ))}
              </ul>
            </div>
          )}
          {d.old_open_requests.length > 0 && (
            <div className="grid gap-1">
              <p className="text-xs font-medium text-muted-foreground">
                Quote requests open for two months or more ({d.old_open_requests.length})
              </p>
              <ul className="grid divide-y rounded-md border">
                {d.old_open_requests.map((x) => (
                  <li key={x.number} className="flex flex-wrap gap-x-3 px-3 py-1.5">
                    <span className="font-medium">{x.number}</span>
                    <span className="text-xs text-muted-foreground">{x.customer}</span>
                    <span className="ml-auto text-xs tabular-nums text-muted-foreground">{x.days_old} days</span>
                    <Link href="/orders?tab=rfqs" className="text-xs underline underline-offset-2">
                      Open
                    </Link>
                  </li>
                ))}
              </ul>
            </div>
          )}
          {d.engineer_workload.length > 0 && (
            <div className="grid gap-1">
              <p className="text-xs font-medium text-muted-foreground">Reviews waiting on each engineer</p>
              <ul className="grid divide-y rounded-md border">
                {d.engineer_workload.map((w) => (
                  <li key={w.person} className="flex flex-wrap gap-x-3 px-3 py-1.5">
                    <span className="font-medium">{name(w.person)}</span>
                    <span className="ml-auto text-xs tabular-nums">{w.open_reviews}</span>
                    {w.heavy && <span className="text-xs text-warn">a lot: consider sharing them</span>}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </section>
  );
}

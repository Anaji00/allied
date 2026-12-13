'use client';

import Link from 'next/link';
import { useQuery } from '@tanstack/react-query';
import { authFetch } from '@/lib/api';
import { useAuth } from '@/context/AuthContext';

type Item = {
  who: string;
  what: string;
  amount: number | string;
  currency?: string;
  due_on?: string | null;
  overdue?: boolean;
  days_overdue?: number;
  link?: string | null;
  no_payment_plan?: boolean;
};
type Side = {
  count: number;
  total: Record<string, number>;
  overdue_total?: Record<string, number> | number;
  overdue_count?: number;
  due_this_week_count?: number;
  items: Item[];
  /** The server's own sentence for this side, and whether anything is recorded. Never worded here as "owes nothing". */
  say?: string;
  state?: 'owed' | 'none_recorded' | string;
};
type Owed = { as_of?: string; customers_owe_us: Side; we_owe_vendors: Side; text?: string };

/** Each currency stays on its own: amounts in different currencies are never added together. */
const cash = (n: number | string, cur = 'USD') =>
  new Intl.NumberFormat('en-US', { style: 'currency', currency: cur, maximumFractionDigits: 2 }).format(Number(n));
const totals = (t: Record<string, number>) =>
  Object.entries(t ?? {})
    .map(([c, n]) => cash(n, c))
    .join(' + ') || '$0.00';

function Column({ title, side, empty }: { title: string; side: Side; empty: string }) {
  return (
    <div className="grid min-w-0 content-start gap-1.5">
      <h3 className="text-xs font-medium tracking-wide text-muted-foreground uppercase">{title}</h3>
      {side.count === 0 ? (
        <p className="text-[13px] text-muted-foreground">{side.say ?? empty}</p>
      ) : (
        <>
          <p className="text-sm font-semibold tabular-nums">
            {totals(side.total)} <span className="font-normal text-muted-foreground">across {side.count}</span>
          </p>
          {(side.overdue_count ?? 0) > 0 && <p className="text-xs text-bad">{side.overdue_count} overdue</p>}
          <ul className="grid gap-0.5 text-xs">
            {side.items.slice(0, 5).map((i, n) => (
              <li key={n} className="flex flex-wrap gap-x-2">
                {i.link ? (
                  <Link href={i.link} className="underline-offset-2 hover:underline">
                    {i.who}
                  </Link>
                ) : (
                  <span>{i.who}</span>
                )}
                <span className="text-muted-foreground">
                  {cash(i.amount, i.currency)}
                  {i.no_payment_plan
                    ? ', no payment plan set'
                    : i.overdue && i.days_overdue
                      ? `, ${i.days_overdue} days overdue`
                      : i.due_on
                        ? `, due ${i.due_on}`
                        : ''}
                </span>
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  );
}

/** Managers only: who owes us and who we owe. Reading only. */
export function MoneyOwed() {
  const { hasRole } = useAuth();
  const q = useQuery({
    queryKey: ['today', 'money-owed'],
    enabled: hasRole('MANAGER'),
    retry: false,
    staleTime: 60_000,
    queryFn: async (): Promise<Owed | null> => {
      const res = await authFetch('/api/v1/money/owed?limit=50', { cache: 'no-store' }).catch(() => null);
      return res?.ok ? ((await res.json()) as Owed) : null;
    },
  });
  if (!hasRole('MANAGER') || !q.data) return null;
  const c = q.data.customers_owe_us;
  const v = q.data.we_owe_vendors;
  const late = c.overdue_count ?? 0;
  return (
    <details open={late > 0} className="rounded-lg border bg-card px-4 py-2.5" aria-label="Money owed">
      <summary className="cursor-pointer text-sm">
        <span className="font-semibold">Money owed:</span>{' '}
        {c.say ?? (c.count ? `customers owe us ${totals(c.total)}` : 'customers: nothing recorded yet')}
        {late > 0 ? <span className="font-semibold text-bad"> ({late} overdue)</span> : null}
        <span className="text-muted-foreground">
          {' '}
          · {v.say ?? (v.count ? `we owe vendors ${totals(v.total)}` : 'vendors: nothing recorded yet')}
        </span>
      </summary>
      <div className="grid gap-4 pt-3 sm:grid-cols-2">
        <Column title="Customers owe us" side={c} empty="Nothing recorded for customers yet." />
        <Column title="We owe vendors" side={v} empty="Nothing recorded for vendors yet." />
      </div>
    </details>
  );
}

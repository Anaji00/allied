'use client';

import Link from 'next/link';
import { useQuery } from '@tanstack/react-query';
import { useAuth } from '@/context/AuthContext';
import { authFetch } from '@/lib/api';
import { dateTime, money } from '@/lib/format';

async function get<T>(path: string): Promise<T | null> {
  const res = await authFetch(path, { cache: 'no-store' }).catch(() => null);
  return res?.ok ? ((await res.json().catch(() => null)) as T | null) : null;
}

type Unbilled = {
  total: number;
  items: {
    job_id: number;
    job_ref: string;
    title?: string;
    customer?: string;
    sales_order_number?: string | null;
    customer_po_number?: string | null;
    why?: string;
    waiting_days?: number | null;
    invoice_method?: string | null;
    invoice_instructions?: string | null;
    amount_to_bill?: string | null;
  }[];
  sage_file_imported_at?: string | null;
  note?: string;
};

/** Work that is delivered but not yet billed: what the customer still has to be invoiced for, longest waiting first. */
export function UnbilledQueue() {
  const { hasRole } = useAuth();
  const q = useQuery({
    queryKey: ['billing', 'unbilled'],
    enabled: hasRole('OPERATOR'),
    retry: false,
    queryFn: () => get<Unbilled>('/api/v1/billing/unbilled'),
  });
  if (!hasRole('OPERATOR') || !q.data) return null;
  const items = [...(q.data.items ?? [])].sort((a, b) => (b.waiting_days ?? 0) - (a.waiting_days ?? 0));
  return (
    <section className="grid gap-2 rounded-lg border bg-card p-4" aria-label="Delivered, not yet billed">
      <div className="flex flex-wrap items-baseline gap-2">
        <h2 className="text-sm font-semibold">Delivered, not yet billed</h2>
        <span className="text-xs text-muted-foreground">
          {q.data.total} job{q.data.total === 1 ? '' : 's'}
        </span>
        {q.data.sage_file_imported_at && (
          <span className="ml-auto text-xs text-muted-foreground">Sage file last brought in {dateTime(q.data.sage_file_imported_at)}</span>
        )}
      </div>
      {items.length === 0 ? (
        <p className="text-[13px] text-muted-foreground">Nothing is waiting to be billed.</p>
      ) : (
        <ul className="grid divide-y rounded-md border text-[13px]">
          {items.slice(0, 15).map((i) => (
            <li key={i.job_id} className="flex flex-wrap items-center gap-x-3 gap-y-1 px-3 py-1.5">
              <Link href={`/jobs/${encodeURIComponent(i.job_ref)}`} className="font-medium underline underline-offset-2">
                {i.title || i.job_ref}
              </Link>
              <span className="text-xs text-muted-foreground">{i.customer}</span>
              {i.sales_order_number && <span className="text-xs text-muted-foreground">SO {i.sales_order_number}</span>}
              {i.invoice_method && (
                <span
                  className="rounded-full bg-muted px-2 py-0.5 text-[11px] font-medium"
                  title={i.invoice_instructions || undefined}
                >
                  {i.invoice_method === 'email' ? 'AP email' : i.invoice_method}
                </span>
              )}
              {i.why && <span className="text-xs text-muted-foreground">{i.why}</span>}
              <span className="ml-auto text-xs text-muted-foreground">
                {i.waiting_days != null ? `${i.waiting_days} day${i.waiting_days === 1 ? '' : 's'} waiting` : ''}
              </span>
              {i.amount_to_bill != null && <span className="tabular-nums">{money(i.amount_to_bill)}</span>}
            </li>
          ))}
        </ul>
      )}
      {q.data.note && <p className="text-xs text-muted-foreground">{q.data.note}</p>}
    </section>
  );
}

type Cash = {
  items: {
    job_id: number;
    job_ref: string;
    customer?: string;
    invoiced?: string | null;
    cash_in?: string | null;
    still_owed_by_customer?: string | null;
    vendor_committed?: string | null;
    cash_out?: string | null;
    still_to_pay_vendors?: string | null;
    net_cash?: string | null;
  }[];
  sage_file_imported_at?: string | null;
  note?: string;
};

/** For managers: for each job, what has come in from the customer and gone out to vendors, and what is still owed each way. */
export function CashPerJob() {
  const { hasRole } = useAuth();
  const q = useQuery({
    queryKey: ['billing', 'cash'],
    enabled: hasRole('MANAGER'),
    retry: false,
    queryFn: () => get<Cash>('/api/v1/billing/cash'),
  });
  if (!hasRole('MANAGER') || !q.data) return null;
  const items = q.data.items ?? [];
  const head = [
    'Job',
    'Invoiced',
    'Paid by the customer',
    'Still owed to us',
    'Owed to vendors',
    'Paid to vendors',
    'Still to pay vendors',
    'Cash so far',
  ];
  return (
    <section className="grid gap-2 rounded-lg border bg-card p-4" aria-label="Money in and out per job">
      <h2 className="text-sm font-semibold">Money in and out, job by job</h2>
      {items.length === 0 ? (
        <p className="text-[13px] text-muted-foreground">No job has money recorded yet.</p>
      ) : (
        <div className="overflow-x-auto rounded-md border">
          <table className="w-full text-xs">
            <thead className="text-left text-muted-foreground">
              <tr>
                {head.map((h, i) => (
                  <th key={h} className={`px-2 py-1 font-medium ${i ? 'text-right' : ''}`}>
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {items.map((i) => (
                <tr key={i.job_id} className="border-t">
                  <td className="px-2 py-1">
                    <Link href={`/jobs/${encodeURIComponent(i.job_ref)}`} className="font-medium underline underline-offset-2">
                      {i.job_ref}
                    </Link>
                    {i.customer && <span className="block text-muted-foreground">{i.customer}</span>}
                  </td>
                  {[
                    i.invoiced,
                    i.cash_in,
                    i.still_owed_by_customer,
                    i.vendor_committed,
                    i.cash_out,
                    i.still_to_pay_vendors,
                    i.net_cash,
                  ].map((v, k) => (
                    <td key={k} className="px-2 py-1 text-right tabular-nums">
                      {money(v)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {q.data.note && <p className="text-xs text-muted-foreground">{q.data.note}</p>}
    </section>
  );
}

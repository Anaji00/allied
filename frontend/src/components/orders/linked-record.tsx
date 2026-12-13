'use client';

import { useEffect } from 'react';
import { useRouter } from 'next/navigation';
import { parseAsString, useQueryStates } from 'nuqs';
import { useQuery } from '@tanstack/react-query';
import { authFetch } from '@/lib/api';
import { money } from '@/lib/format';

const WORD: Record<string, string> = {
  so: 'sales order',
  po: 'purchase order',
  rfq: 'quote request',
  shipment: 'shipment',
  invoice: 'invoice',
  product: 'part',
};

/**
 * Other screens link here as /orders?kind=so&ref=12930. This finds that one record and goes to the page that shows it;
 * when nothing matches it says so in a sentence, instead of leaving a plain, unfiltered list.
 */
export function LinkedRecord() {
  const router = useRouter();
  const [p] = useQueryStates({ kind: parseAsString, ref: parseAsString });
  const kind = p.kind ?? '';
  // "SO-12930" and "12930" are the same sales order; a link with nothing left after that is not sent anywhere.
  const raw = (p.ref ?? '').trim();
  const ref = kind === 'so' ? raw.replace(/^SO[-\s]*/i, '').trim() : raw;
  const known = Boolean(kind && kind in WORD);
  const on = known && Boolean(ref);
  const found = useQuery({
    enabled: on,
    queryKey: ['linked-record', kind, ref],
    retry: false,
    staleTime: 60_000,
    queryFn: async (): Promise<{ to?: string; note?: string; sageOnly?: boolean; choices?: { label: string; link: string }[] }> => {
      const get = async (path: string) => {
        const res = await authFetch(path, { cache: 'no-store' }).catch(() => null);
        return res?.ok ? ((await res.json().catch(() => null)) as Record<string, unknown> | null) : null;
      };
      // The orders book resolves the number itself (including a sales order that only exists in Sage): ask it first.
      if (kind === 'so' || kind === 'rfq' || kind === 'po') {
        const res = await authFetch(`/api/v1/book?area=orders&kind=${encodeURIComponent(kind)}&ref=${encodeURIComponent(ref)}&limit=2`, {
          cache: 'no-store',
        }).catch(() => null);
        // The server's own plain sentence for a reference it cannot use (400).
        if (res?.status === 400) {
          const bad = (await res.json().catch(() => null)) as { detail?: unknown } | null;
          return { note: typeof bad?.detail === 'string' ? bad.detail : 'No reference in this link.' };
        }
        const book = (res?.ok ? await res.json().catch(() => null) : null) as {
          rows?: {
            link?: string;
            sage_only?: boolean;
            ref?: string;
            kind?: string;
            job_ref?: string | null;
            status?: unknown;
            cancelled?: boolean;
            cells?: Record<string, { value?: unknown }>;
          }[];
        } | null;
        // More than one match for one reference: never guess, let the person pick.
        if ((book?.rows?.length ?? 0) > 1) {
          const label = (r: NonNullable<typeof book>['rows'] extends (infer R)[] | undefined ? R : never) =>
            [
              r.kind ? WORD[r.kind] : '',
              r.ref?.replace(/^(id|po)-/, '').replace(/^draft-/, 'draft '),
              r.cells?.customer_name?.value ? String(r.cells.customer_name.value) : '',
            ]
              .filter(Boolean)
              .join(' · ');
          return {
            choices: book!.rows!.filter((r) => r.link && !/[?&]kind=/.test(r.link)).map((r) => ({ label: label(r), link: r.link! })),
            note: `More than one record matches ${ref}. Pick one:`,
          };
        }
        const row = book?.rows?.[0];
        if (kind === 'po' && row) {
          if (row.cancelled === true || String(row.status ?? '').toUpperCase() === 'CANCELLED')
            return { note: 'This purchase order was cancelled.' };
          if (row.job_ref) return { to: `/jobs/${encodeURIComponent(row.job_ref)}?tab=purchasing` };
        }
        if (row?.link && !/[?&]kind=/.test(row.link)) return { to: row.link };
        if (row?.sage_only) {
          // Read only: say what the book knows about it, in one line.
          const c = (k: string) => (row.cells?.[k]?.value == null || row.cells[k].value === '' ? '' : String(row.cells[k].value));
          const bits = [
            c('customer_name'),
            c('customer_po_number') ? `their PO ${c('customer_po_number')}` : '',
            c('status_word'),
            c('total_revenue') ? money(c('total_revenue')) : '',
          ].filter(Boolean);
          return { note: `Sales order ${ref}${bits.length ? `: ${bits.join(' · ')}` : ''}. Read only here.`, sageOnly: true };
        }
      }
      if (kind === 'product') {
        const cat = await get(`/api/v1/catalog/items?q=${encodeURIComponent(ref)}&limit=5`);
        const items = ((cat?.items ?? cat?.results ?? []) as { name?: string; description?: string; id?: unknown }[]).slice(0, 5);
        return {
          note: items.length
            ? `Part ${ref} is in the parts catalogue (no page here): ${items.map((i) => i.name ?? i.description ?? String(i.id)).join(' · ')}.`
            : `No part ${ref} found in the parts catalogue.`,
        };
      }
      if (kind === 'rfq' && /^\d+$/.test(ref)) return { to: `/orders?tab=rfqs&id=${encodeURIComponent(ref)}` };
      if (kind === 'shipment') return { to: `/shipments?id=${encodeURIComponent(ref)}` };
      if (kind === 'po' && /^\d+$/.test(ref)) {
        const po = await get(`/api/v1/purchase-orders/${ref}`);
        const jobRef = (po?.job_ref ?? (po?.job as { ref?: string } | undefined)?.ref) as string | undefined;
        return jobRef ? { to: `/jobs/${encodeURIComponent(jobRef)}?tab=purchasing` } : {};
      }
      // Sales orders and invoices: the one search for the whole app knows where each number lives.
      const r = (await get(`/api/v1/search?q=${encodeURIComponent(ref)}&limit=8`)) as {
        groups?: { type: string; hits: { ref?: string; title?: string; sub?: string; link?: string }[] }[];
      } | null;
      const types = kind === 'so' ? ['order', 'sales_order'] : kind === 'rfq' ? ['rfq'] : ['invoice', 'sales_order', 'order'];
      for (const g of r?.groups ?? [])
        if (types.includes(g.type)) {
          const hit = g.hits.find((h) => String(h.ref ?? '') === ref || (h.title ?? '').includes(ref));
          if (!hit) continue;
          // A link that comes back to this same "kind" form would loop: only a real page is a place to go.
          if (hit.link && !/[?&]kind=/.test(hit.link)) return { to: hit.link };
          // Known, but only in Sage: say what is known about it instead of a bare "not found".
          return {
            note: `${hit.title ?? `${WORD[kind]} ${ref}`}${hit.sub ? ` (${hit.sub})` : ''} is only in Sage: there is no order page for it here.`,
          };
        }
      return {};
    },
  });
  const target = found.data?.to;
  useEffect(() => {
    if (target) router.replace(target);
  }, [target, router]);
  if (known && !ref)
    return (
      <p role="status" className="rounded-md bg-warn-soft px-3 py-2 text-[13px] text-warn">
        No reference in this link.
      </p>
    );
  if (!on || found.isPending || target) return null;
  return (
    <p role="status" className="flex flex-wrap items-center gap-2 rounded-md bg-warn-soft px-3 py-2 text-[13px] text-warn">
      {found.data?.sageOnly && (
        <span className="rounded-full border border-current px-2 py-px text-[11px] font-medium">Only in Sage: no order page here</span>
      )}
      {found.data?.note ?? `No ${WORD[kind]} ${ref} found here.${kind === 'so' || kind === 'invoice' ? ' It may only exist in Sage.' : ''}`}
      {found.data?.choices?.map((c) => (
        <button key={c.link} type="button" className="underline underline-offset-2" onClick={() => router.push(c.link)}>
          {c.label}
        </button>
      ))}
    </p>
  );
}

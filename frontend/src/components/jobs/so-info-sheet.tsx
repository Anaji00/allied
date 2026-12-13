'use client';

import { useState } from 'react';
import { Printer } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Textarea } from '@/components/ui/textarea';
import { day, poLabel } from '@/lib/format';
import type { Job } from './job-types';

const esc = (v: unknown) =>
  String(v ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');

/**
 * 1-click printable Sales Order Info Sheet — replaces writing the job summary sheet by hand
 * after issuing vendor POs. Auto-fills from the Job, Sales Order, Customer PO, Vendor POs,
 * items, and Thursday sailing target.
 */
export function SoInfoSheetButton({ job }: { job: Job }) {
  const [open, setOpen] = useState(false);
  const [notes, setNotes] = useState('');

  const pos = (job.purchase_orders ?? []).filter((p) => p.status !== 'CANCELLED') as (NonNullable<Job['purchase_orders']>[number] & {
    lines?: { quantity?: number | string; qty?: number | string; description?: string; revision?: string | null }[];
    terms?: string | null;
    ship_via?: string | null;
  })[];
  const making = (job.making ?? []).filter((m) => m.sentence);
  const soNumber = job.sales_order?.number ?? '';
  const customerPo = job.sales_order?.customer_reference ?? job.customer_reference ?? '';
  const lines = pos.flatMap((p) =>
    (p.lines ?? []).map((l) => ({
      po: p.po_number ? poLabel(p.po_number) : 'Draft PO',
      vendor: p.vendor,
      qty: l.quantity ?? l.qty ?? '',
      description: l.description ?? '',
      revision: l.revision ?? '',
    })),
  );

  function printSheet() {
    const win = window.open('', '_blank', 'width=900,height=780');
    if (!win) {
      window.print();
      return;
    }
    const today = new Date().toLocaleDateString('en-US', { year: 'numeric', month: 'short', day: 'numeric' });
    const poRows = pos.length
      ? pos
          .map(
            (p) => `<tr>
              <td>${esc(p.po_number ? poLabel(p.po_number) : 'Draft')}</td>
              <td>${esc(p.vendor)}</td>
              <td>${esc(p.status)}</td>
              <td>${esc((p as { terms?: string | null }).terms || '—')}</td>
              <td>${esc((p as { ship_via?: string | null }).ship_via || '—')}</td>
            </tr>`,
          )
          .join('')
      : '<tr><td colspan="5">No vendor POs issued yet</td></tr>';

    const itemRows = lines.length
      ? lines
          .map(
            (l) => `<tr>
              <td>${esc(l.qty)}</td>
              <td>${esc(l.description)}</td>
              <td>${esc(l.revision || '—')}</td>
              <td>${esc(l.vendor)} (${esc(l.po)})</td>
            </tr>`,
          )
          .join('')
      : '<tr><td colspan="4">See attached quote / PO</td></tr>';

    const sailingBlock = making.length
      ? `<div class="box"><h3>Production &amp; Thursday Sailing</h3><ul>${making
          .map(
            (m) =>
              `<li><strong>${esc(m.vendor || 'Vendor')}</strong>${m.po_number ? ` (${esc(poLabel(m.po_number))})` : ''}: ${esc(m.sentence)}</li>`,
          )
          .join('')}</ul></div>`
      : '';

    win.document.write(`<!doctype html>
<html>
<head>
  <meta charset="utf-8" />
  <title>Sales Order Info Sheet — ${esc(job.ref)}</title>
  <style>
    body { font-family: Arial, Helvetica, sans-serif; color: #111; margin: 28px; font-size: 13px; line-height: 1.45; }
    header { display: flex; justify-content: space-between; align-items: baseline; border-bottom: 2px solid #111; padding-bottom: 8px; margin-bottom: 16px; }
    h1 { font-size: 18px; margin: 0; }
    h3 { font-size: 13px; text-transform: uppercase; letter-spacing: .04em; margin: 0 0 6px; color: #333; }
    .grid { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; margin-bottom: 14px; }
    .box { border: 1px solid #bbb; border-radius: 6px; padding: 10px 12px; margin-bottom: 12px; }
    .kv { display: grid; grid-template-columns: 130px 1fr; gap: 4px 8px; }
    .k { color: #555; font-weight: 600; }
    table { width: 100%; border-collapse: collapse; margin-top: 6px; }
    th, td { border: 1px solid #ccc; padding: 6px 8px; text-align: left; }
    th { background: #f3f4f6; font-size: 12px; }
    .checks { display: grid; grid-template-columns: 1fr 1fr; gap: 6px 16px; margin-top: 6px; }
    .chk { display: flex; align-items: center; gap: 6px; }
    .sq { display: inline-block; width: 13px; height: 13px; border: 1.5px solid #111; }
    @media print { body { margin: 14px; } }
  </style>
</head>
<body>
  <header>
    <div>
      <h1>ALLIED WELDING SYSTEMS — Sales Order Info Sheet</h1>
      <div>Job <strong>${esc(job.ref)}</strong>${job.title ? ` · ${esc(job.title)}` : ''}</div>
    </div>
    <div>Printed ${esc(today)}</div>
  </header>

  <div class="grid">
    <div class="box">
      <h3>Customer &amp; Sales Order</h3>
      <div class="kv">
        <span class="k">Customer:</span><span>${esc(job.customer || '—')}</span>
        <span class="k">Sales Order #:</span><span>${esc(soNumber || 'Not linked yet')}</span>
        <span class="k">Customer PO:</span><span>${esc(customerPo ? poLabel(customerPo) : '—')}</span>
        <span class="k">Job Stage:</span><span>${esc(job.stage || '—')}</span>
        <span class="k">Updated:</span><span>${esc(job.updated_at ? day(job.updated_at) : '—')}</span>
      </div>
    </div>
    <div class="box">
      <h3>Workflow Checklist</h3>
      <div class="checks">
        <div class="chk"><span class="sq"></span> Vendor PI &amp; Deposit Paid</div>
        <div class="chk"><span class="sq"></span> Product Photos Approved (Eng)</div>
        <div class="chk"><span class="sq"></span> Sent to Jane (PO + Packing List)</div>
        <div class="chk"><span class="sq"></span> POD &amp; Freight Bill In (Karissa)</div>
        <div class="chk"><span class="sq"></span> Inland Freight Added to SO</div>
        <div class="chk"><span class="sq"></span> Invoice Sent (Coupa / AP / SAP)</div>
      </div>
    </div>
  </div>

  ${sailingBlock}

  <div class="box">
    <h3>Vendor Purchase Orders</h3>
    <table>
      <thead><tr><th>Allied PO #</th><th>Vendor</th><th>Status</th><th>Terms</th><th>Ship Via</th></tr></thead>
      <tbody>${poRows}</tbody>
    </table>
  </div>

  <div class="box">
    <h3>Items</h3>
    <table>
      <thead><tr><th style="width:70px">Qty</th><th>Description</th><th style="width:90px">Rev</th><th style="width:180px">Vendor / PO</th></tr></thead>
      <tbody>${itemRows}</tbody>
    </table>
  </div>

  ${notes.trim() ? `<div class="box"><h3>Office / Shipping Notes</h3><p style="white-space:pre-wrap;margin:0">${esc(notes.trim())}</p></div>` : ''}
</body>
</html>`);
    win.document.close();
    win.focus();
    setTimeout(() => win.print(), 200);
  }

  return (
    <>
      <Button
        size="sm"
        variant="outline"
        title="Allied’s own one-page Sales Order Information form for this job."
        onClick={() => setOpen(true)}
      >
        <Printer /> SO Info Sheet
      </Button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="max-h-[90svh] overflow-y-auto sm:max-w-2xl">
          <DialogHeader>
            <DialogTitle>Sales Order Info Sheet — {job.ref}</DialogTitle>
            <DialogDescription>
              Auto-filled from this job so nobody has to write it by hand. Add any extra office note and click Print.
            </DialogDescription>
          </DialogHeader>
          <div className="grid gap-3 text-[13px]">
            <div className="grid gap-1 rounded-md border bg-muted/30 p-3 sm:grid-cols-2">
              <div>
                <span className="text-xs text-muted-foreground">Customer: </span>
                <span className="font-medium">{job.customer || '—'}</span>
              </div>
              <div>
                <span className="text-xs text-muted-foreground">Sales Order #: </span>
                <span className="font-mono font-medium">{soNumber || 'Not linked yet'}</span>
              </div>
              <div>
                <span className="text-xs text-muted-foreground">Vendor POs: </span>
                <span className="font-medium">
                  {pos.length ? pos.map((p) => `${p.vendor} (${p.po_number ? poLabel(p.po_number) : 'Draft'})`).join(', ') : 'None yet'}
                </span>
              </div>
              <div>
                <span className="text-xs text-muted-foreground">Items: </span>
                <span className="font-medium">
                  {lines.length} line{lines.length === 1 ? '' : 's'}
                </span>
              </div>
            </div>
            {making.length > 0 && (
              <div className="rounded-md border px-3 py-2 text-xs">
                <p className="font-medium">Production &amp; Thursday sailing:</p>
                {making.map((m, i) => (
                  <p key={i} className="text-muted-foreground">
                    {m.vendor}: {m.sentence}
                  </p>
                ))}
              </div>
            )}
            <label className="grid gap-1 text-xs font-medium">
              Extra notes for the printed sheet (optional)
              <Textarea
                rows={3}
                value={notes}
                onChange={(e) => setNotes(e.target.value)}
                placeholder="e.g. Customer needs delivery before plant shutdown; submit final invoice via Coupa…"
              />
            </label>
          </div>
          <DialogFooter>
            <Button variant="ghost" onClick={() => setOpen(false)}>
              Close
            </Button>
            <Button onClick={printSheet}>
              <Printer /> Print / Save PDF
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}

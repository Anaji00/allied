'use client';

import { useState } from 'react';
import { Check, Copy, FileText, PackageCheck, Printer } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Textarea } from '@/components/ui/textarea';
import { InlineAiBar } from '@/components/ai/inline-ai-bar';
import { FileChip } from '@/components/data/item-files';
import { poLabel } from '@/lib/format';
import { downloadBlob, type Job } from './job-types';
import type { PO } from './po-card';

const TEMPLATE_KEY = 'allied.shipping_instructions.template';
const DEFAULT_TEMPLATE = `ALLIED WELDING SYSTEMS — VENDOR SHIPPING INSTRUCTIONS
1. Mark Allied PO # clearly on every crate, carton, and packing list.
2. Send finished-product measurement photos to Allied for Engineering approval BEFORE crating or booking pickup.
3. Do NOT include any customer name, customer PO, or pricing on export crates or packing lists.
4. Sea shipments from China sail weekly on Thursday — confirm ready date early so we do not miss the Thursday cutoff.
5. Once Engineering approves photos, Allied will notify our freight forwarder (Jane) with the PO # and packing list to arrange pickup.`;

function loadTemplate() {
  try {
    return localStorage.getItem(TEMPLATE_KEY) || DEFAULT_TEMPLATE;
  } catch {
    return DEFAULT_TEMPLATE;
  }
}

/**
 * 1-click Vendor PO Packet: bundles everything Allied sends to a vendor when issuing a PO:
 * 1) Allied PO PDF, 2) Vendor's original quote, 3) Allied's approved drawings, 4) Internal Shipping Instructions template.
 */
export function VendorPoPacketButton({ job, po }: { job: Job; po: PO }) {
  const [open, setOpen] = useState(false);
  const [instructions, setInstructions] = useState<string>(() => (typeof window !== 'undefined' ? loadTemplate() : DEFAULT_TEMPLATE));
  const [copied, setCopied] = useState(false);

  const drawings = job.design?.files ?? [];
  const poName = po.po_number ? poLabel(po.po_number) : `Draft PO #${po.id}`;

  function saveTemplate(next: string) {
    setInstructions(next);
    try {
      localStorage.setItem(TEMPLATE_KEY, next);
    } catch {
      // ignore storage errors
    }
  }

  async function copyInstructions() {
    const filled = `${instructions}\n\nReference: ${poName} · Vendor: ${po.vendor}${job.ref ? ` · Job: ${job.ref}` : ''}`;
    try {
      await navigator.clipboard.writeText(filled);
      setCopied(true);
      toast.success('Shipping instructions copied');
      setTimeout(() => setCopied(false), 2000);
    } catch {
      toast.error('Could not copy to clipboard');
    }
  }

  function printInstructions() {
    const win = window.open('', '_blank', 'width=760,height=640');
    if (!win) return;
    const body = `${instructions}\n\nReference: ${poName} · Vendor: ${po.vendor}${job.ref ? ` · Job: ${job.ref}` : ''}`
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;');
    win.document.write(
      `<!doctype html><html><head><meta charset="utf-8"/><title>Shipping Instructions — ${poName}</title><style>body{font-family:Arial,sans-serif;margin:32px;white-space:pre-wrap;line-height:1.6;font-size:14px;}</style></head><body>${body}</body></html>`,
    );
    win.document.close();
    win.focus();
    setTimeout(() => win.print(), 150);
  }

  return (
    <>
      <Button size="xs" variant="outline" onClick={() => setOpen(true)}>
        <PackageCheck className="size-3.5" /> PO Packet
      </Button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="max-h-[90svh] overflow-y-auto sm:max-w-xl">
          <DialogHeader>
            <DialogTitle>Vendor PO Packet — {poName}</DialogTitle>
            <DialogDescription>
              Everything that goes to {po.vendor} when issuing this PO: Allied PO, their original quote, Allied drawings, and shipping instructions.
            </DialogDescription>
          </DialogHeader>
          <div className="grid gap-3 text-[13px]">
            <div className="grid gap-1.5 rounded-md border p-3">
              <div className="flex items-center justify-between gap-2">
                <span className="font-medium">1. Allied Purchase Order ({poName})</span>
                <Button
                  size="xs"
                  variant="outline"
                  onClick={() =>
                    void downloadBlob(`/api/v1/purchase-orders/${po.id}/pdf`, `${po.po_number || `PO-${po.id}`}.pdf`).catch((e: Error) =>
                      toast.error('Could not download PO PDF', { description: e.message }),
                    )
                  }
                >
                  <FileText className="size-3.5" /> Download PO PDF
                </Button>
              </div>
              <p className="text-xs text-muted-foreground">
                2. Vendor&apos;s original quote: attach or verify under <strong>Files &amp; discussion</strong> on this job so the vendor sees their exact quoted pricing &amp; specs.
              </p>
              <div className="grid gap-1 pt-1">
                <span className="font-medium">3. Allied Approved Drawings ({drawings.length})</span>
                {drawings.length > 0 ? (
                  <div className="flex flex-wrap gap-1.5">
                    {drawings.map((f) => (
                      <FileChip key={f.id} file={{ id: Number(f.id), filename: f.name, size: f.size ?? 0 }} />
                    ))}
                  </div>
                ) : (
                  <span className="text-xs text-muted-foreground">
                    No drawings uploaded on this job yet (OK if sent via monday chat or text spec).
                  </span>
                )}
              </div>
            </div>

            <div className="grid gap-1.5 rounded-md border p-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-medium">4. Allied Shipping Instructions Template</span>
                <div className="flex gap-1.5">
                  <Button size="xs" variant="outline" onClick={() => void copyInstructions()}>
                    {copied ? <Check className="size-3.5" /> : <Copy className="size-3.5" />}
                    {copied ? 'Copied' : 'Copy'}
                  </Button>
                  <Button size="xs" variant="outline" onClick={printInstructions}>
                    <Printer className="size-3.5" /> Print
                  </Button>
                </div>
              </div>
              <Textarea rows={7} value={instructions} onChange={(e) => saveTemplate(e.target.value)} className="text-xs" />
              <InlineAiBar text={instructions} onChange={saveTemplate} mode="email" audience="vendor" />
              <p className="text-[11px] text-muted-foreground">
                Edits save automatically as your office default template for future vendor POs.
              </p>
            </div>
          </div>
          <DialogFooter>
            <Button variant="ghost" onClick={() => setOpen(false)}>
              Done
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}

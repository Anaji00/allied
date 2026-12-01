'use client';

import { useState } from 'react';
import { useMutation, useQuery } from '@tanstack/react-query';
import { toast } from 'sonner';
import { Loader2, Plus, Trash2 } from 'lucide-react';
import { Field } from '@/components/data/filters';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { useAuth } from '@/context/AuthContext';
import { authFetch } from '@/lib/api';
import type { Job } from './job-types';

type Template = { present?: boolean; text?: string; where?: string; note?: string; unreadable?: boolean };
type Result = {
  drafted: { vendor: string; to: string; attachments?: string[] }[];
  skipped: { vendor: string; reason: string; fix?: string; typed_email?: string | null }[];
  shipping_template?: { present?: boolean; note?: string };
  message?: string;
};

/** Ask several vendors for a price on a job. One draft per vendor, each to the address in the vendor master, with the design files and no prices or customer. Nothing is sent. */
export function AskVendorsForPrice({ job }: { job: Job }) {
  const { hasRole } = useAuth();
  const [open, setOpen] = useState(false);
  const [rows, setRows] = useState<{ vendor: string; email: string }[]>([{ vendor: '', email: '' }]);
  const [note, setNote] = useState('');
  const [result, setResult] = useState<Result | null>(null);
  const tpl = useQuery({
    queryKey: ['vendor-price-requests', 'template'],
    enabled: open && hasRole('OPERATOR'),
    retry: false,
    queryFn: async () => {
      const res = await authFetch('/api/v1/vendor-price-requests/shipping-template', { cache: 'no-store' }).catch(() => null);
      return res?.ok ? ((await res.json().catch(() => null)) as Template | null) : null;
    },
  });
  const make = useMutation({
    mutationFn: async () => {
      const res = await authFetch('/api/v1/vendor-price-requests', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          job: job.ref,
          vendors: rows
            .filter((r) => r.vendor.trim())
            .map((r) => ({ vendor: r.vendor.trim(), ...(r.email.trim() ? { email: r.email.trim() } : {}) })),
          ...(note.trim() ? { note: note.trim() } : {}),
        }),
      });
      const body = (await res.json().catch(() => null)) as (Result & { detail?: unknown }) | null;
      if (res.status === 404 && typeof body?.detail !== 'string') throw new Error('This isn’t switched on yet. Tell your administrator.');
      if (!res.ok) throw new Error(typeof body?.detail === 'string' ? body.detail : `That didn’t work (${res.status}).`);
      return body as Result;
    },
    onSuccess: (r) => {
      setResult(r);
      if (r.drafted.length)
        toast.success(`${r.drafted.length} draft${r.drafted.length === 1 ? '' : 's'} made`, {
          description: 'They are in Email, waiting for your OK. Nothing was sent.',
        });
    },
    onError: (e) => toast.error('The drafts were not made', { description: e.message }),
  });
  const addVendor = useMutation({
    mutationFn: async (s: { vendor: string; typed_email?: string | null }) => {
      const res = await authFetch('/api/v1/vendor-contacts', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: s.vendor, company: s.vendor, email: s.typed_email }),
      });
      const out = (await res.json().catch(() => null)) as { detail?: unknown } | null;
      if (!res.ok) throw new Error(typeof out?.detail === 'string' ? out.detail : `That didn’t save (${res.status}).`);
    },
    onSuccess: (_d, s) => {
      toast.success(`${s.vendor} is on the vendor list`, { description: 'Press “Make the drafts” again.' });
      setResult(null);
    },
    onError: (e) => toast.error('The vendor was not added', { description: e.message }),
  });
  if (!hasRole('OPERATOR')) return null;
  const set = (i: number, patch: Partial<{ vendor: string; email: string }>) =>
    setRows((cur) => cur.map((r, j) => (j === i ? { ...r, ...patch } : r)));
  return (
    <>
      <Button
        size="sm"
        variant="outline"
        onClick={() => {
          setOpen(true);
          setResult(null);
        }}
      >
        Ask vendors for a price
      </Button>
      {open && (
        <Dialog open onOpenChange={(o) => !o && setOpen(false)}>
          <DialogContent className="max-h-[90svh] overflow-y-auto sm:max-w-lg">
            <DialogHeader>
              <DialogTitle>Ask vendors for a price</DialogTitle>
              <DialogDescription>
                One draft per vendor, with the design files and no prices and no customer name. The address comes from the vendor list. You
                check each draft before it goes.
              </DialogDescription>
            </DialogHeader>
            {tpl.data && (
              <p
                className={`rounded-md px-3 py-2 text-xs ${tpl.data.present ? 'bg-muted/40 text-muted-foreground' : 'bg-warn-soft text-warn'}`}
              >
                {tpl.data.present
                  ? 'The shipping instructions are added to each draft.'
                  : (tpl.data.note ?? 'No shipping instructions are on file yet, so the drafts go without them.')}
              </p>
            )}
            {!result ? (
              <div className="grid gap-3">
                <div className="grid gap-2">
                  {rows.map((r, i) => (
                    <div key={i} className="grid grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto] items-center gap-2">
                      <Input
                        aria-label="Vendor"
                        placeholder="Vendor name"
                        value={r.vendor}
                        onChange={(e) => set(i, { vendor: e.target.value })}
                      />
                      <Input
                        aria-label="Email, to add a vendor who is not on the list yet"
                        placeholder="Email (only for a new vendor)"
                        value={r.email}
                        onChange={(e) => set(i, { email: e.target.value })}
                      />
                      <Button
                        type="button"
                        size="icon-xs"
                        variant="ghost"
                        aria-label="Remove this vendor"
                        onClick={() => setRows((c) => (c.length > 1 ? c.filter((_, j) => j !== i) : c))}
                      >
                        <Trash2 />
                      </Button>
                    </div>
                  ))}
                  {rows.length < 10 && (
                    <Button
                      type="button"
                      size="xs"
                      variant="ghost"
                      className="justify-self-start"
                      onClick={() => setRows((c) => [...c, { vendor: '', email: '' }])}
                    >
                      <Plus /> Add a vendor
                    </Button>
                  )}
                </div>
                <Field label="A note for the vendors (optional, no prices)">
                  <Input value={note} onChange={(e) => setNote(e.target.value)} />
                </Field>
              </div>
            ) : (
              <div className="grid gap-2 text-[13px]">
                {result.drafted.map((d) => (
                  <p key={d.vendor}>
                    <span className="font-medium">{d.vendor}</span>: draft to {d.to}
                    {d.attachments?.length ? `, with ${d.attachments.join(', ')}` : ', with no files attached'}.
                  </p>
                ))}
                {result.skipped.map((s) => (
                  <div key={s.vendor} className="grid gap-1 rounded-md bg-warn-soft px-3 py-2 text-warn">
                    <p>
                      <span className="font-medium">{s.vendor}</span> was skipped: {s.reason}
                    </p>
                    {s.fix === 'add_vendor_contact' &&
                      (s.typed_email ? (
                        <div>
                          <Button size="xs" variant="outline" disabled={addVendor.isPending} onClick={() => addVendor.mutate(s)}>
                            Add {s.vendor} ({s.typed_email}) to the vendor list
                          </Button>
                        </div>
                      ) : (
                        <p className="text-xs">Type their email next to the name, or add them under Contacts, People, then ask again.</p>
                      ))}
                  </div>
                ))}
                <p className="text-xs text-muted-foreground">
                  {result.message ?? 'The drafts are in Email, waiting for your OK. Nothing was sent.'}
                </p>
              </div>
            )}
            <DialogFooter>
              <Button variant="ghost" onClick={() => setOpen(false)}>
                {result ? 'Close' : 'Cancel'}
              </Button>
              {!result && (
                <Button disabled={!rows.some((r) => r.vendor.trim()) || make.isPending} onClick={() => make.mutate()}>
                  {make.isPending && <Loader2 className="animate-spin" />} Make the drafts
                </Button>
              )}
            </DialogFooter>
          </DialogContent>
        </Dialog>
      )}
    </>
  );
}

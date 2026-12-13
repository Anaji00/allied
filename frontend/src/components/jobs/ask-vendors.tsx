'use client';

import { useRouter } from 'next/navigation';
import { useState } from 'react';
import { useMutation, useQuery } from '@tanstack/react-query';
import { toast } from 'sonner';
import { Loader2, Plus, Trash2 } from 'lucide-react';
import { Field } from '@/components/data/filters';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import { SuggestInput } from '@/components/data/pick';
import { useSuppliers } from '@/components/orders/use-orders';
import { isInternalVendor } from './vendor-pick';
import { useAuth } from '@/context/AuthContext';
import { authFetch } from '@/lib/api';
import { ask } from '@/lib/ask';
import type { Job } from './job-types';

type Template = { present?: boolean; text?: string; where?: string; note?: string; unreadable?: boolean };
type Result = {
  drafted: { vendor: string; to: string; attachments?: string[] }[];
  skipped: {
    vendor: string;
    reason: string;
    fix?: string;
    typed_email?: string | null;
    action?: { label: string; method: string; path: string; body?: Record<string, unknown> } | null;
    needs_email?: boolean;
    ask_a_manager?: { label?: string; who?: string; text?: string } | null;
  }[];
  shipping_template?: { present?: boolean; note?: string };
  message?: string;
  /** Nothing to ask for yet: the request has no lines. `add_items` is where the lines are saved. */
  needs_items?: boolean;
  add_items?: { method: string; path: string; body?: unknown };
};

/** Ask several vendors for a price on a job. One draft per vendor, each to the address in the vendor master, with the design files and no prices or customer. Nothing is sent. */
export function AskVendorsForPrice({ job, primary = false }: { job: Job; primary?: boolean }) {
  const { hasRole } = useAuth();
  const suppliers = useSuppliers();
  const [open, setOpen] = useState(false);
  const [rows, setRows] = useState<{ vendor: string; email: string }[]>([{ vendor: '', email: '' }]);
  const [note, setNote] = useState('');
  const router = useRouter();
  const [result, setResult] = useState<Result | null>(null);
  const [itemsText, setItemsText] = useState('');
  // The address for an unlisted vendor, when none was typed beside the name.
  const [newEmail, setNewEmail] = useState<Record<string, string>>({});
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
      if (res.status === 404 && typeof body?.detail !== 'string')
        throw new Error('This isn’t turned on yet. Ask whoever looks after the app.');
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
  const saveItems = useMutation({
    mutationFn: async () => {
      const items = itemsText
        .split('\n')
        .map((l) => l.trim())
        .filter(Boolean)
        .map((l) => {
          const m = l.match(/^(\d+)\s*(?:x|×)?\s+(.+)$/i);
          return m ? { quantity: Number(m[1]), description: m[2] } : { quantity: 1, description: l };
        });
      const a = result?.add_items;
      if (!a) throw new Error('There is nowhere to save the lines.');
      const res = await authFetch(a.path, {
        method: a.method,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...(a.body as object), items }),
      });
      const out = (await res.json().catch(() => null)) as { detail?: unknown } | null;
      if (!res.ok) throw new Error(typeof out?.detail === 'string' ? out.detail : `That didn’t save (${res.status}).`);
    },
    onSuccess: () => {
      setResult(null);
      setItemsText('');
      make.mutate();
    },
    onError: (e) => toast.error('The lines were not saved', { description: e.message }),
  });
  // Adding a vendor to the vendor list: the server previews it, the person confirms, and only then is it written.
  const addVendor = useMutation({
    mutationFn: async (s: Result['skipped'][number]) => {
      const act = s.action;
      if (!act) throw new Error('Only a manager can add a vendor to the vendor list.');
      const post = async (extra: Record<string, unknown>) => {
        const res = await authFetch(act.path, {
          method: act.method,
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            ...(act.body ?? {}),
            ...((s.typed_email ?? newEmail[s.vendor]?.trim()) ? { email: s.typed_email ?? newEmail[s.vendor].trim() } : {}),
            ...extra,
          }),
        });
        const out = (await res.json().catch(() => null)) as {
          detail?: unknown;
          added?: boolean;
          version?: string;
          message?: string;
        } | null;
        if (!res.ok) throw new Error(typeof out?.detail === 'string' ? out.detail : `That didn’t save (${res.status}).`);
        return out ?? {};
      };
      if (act.method.toUpperCase() === 'PATCH') {
        // A listed vendor with no address: one confirmed save of the address.
        const email = (s.typed_email ?? newEmail[s.vendor] ?? '').trim();
        if (!(await ask(`Save ${email} as the address for ${s.vendor}?`, { yes: 'Yes, save it' }))) return false;
        const res = await authFetch(act.path, {
          method: 'PATCH',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ ...(act.body ?? {}), text: email }),
        });
        if (!res.ok) {
          const out = (await res.json().catch(() => null)) as { detail?: unknown } | null;
          throw new Error(typeof out?.detail === 'string' ? out.detail : `That didn’t save (${res.status}).`);
        }
        return true;
      }
      const preview = await post({});
      if (!(await ask(preview.message ?? `Add ${s.vendor} to the vendor list?`, { yes: 'Yes, add them' }))) return false;
      await post({ confirm: true, version: preview.version });
      return true;
    },
    onSuccess: (added, s) => {
      if (!added) return;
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
        variant={primary ? 'default' : 'outline'}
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
                One draft per vendor,{' '}
                {job.design?.files?.length ? 'with the design files' : 'without design files (none are added to this job yet)'} and no
                prices and no customer name. The address comes from the vendor list. You check each draft before it goes.
              </DialogDescription>
            </DialogHeader>
            {tpl.data && (
              <p
                className={`rounded-md px-3 py-2 text-xs ${tpl.data.present ? 'bg-muted/40 text-muted-foreground' : 'bg-warn-soft text-warn'}`}
              >
                {tpl.data.present
                  ? 'The shipping instructions are added to each draft.'
                  : (tpl.data.note ?? 'No shipping instructions are on file yet, so the drafts go without them.') +
                    ' A manager adds the shipping paragraph in Admin, under Settings.'}
              </p>
            )}
            {!result ? (
              <div className="grid gap-3">
                {(job.suggested_vendors ?? []).some((v) => !rows.some((r) => r.vendor === v.vendor)) && (
                  <div className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
                    <span>Used before:</span>
                    {(job.suggested_vendors ?? [])
                      .filter((v) => !rows.some((r) => r.vendor === v.vendor))
                      .map((v) => (
                        <Button
                          key={v.vendor}
                          type="button"
                          size="xs"
                          variant="outline"
                          title={v.why}
                          onClick={() =>
                            setRows((c) =>
                              c.some((r) => !r.vendor.trim())
                                ? c.map((r, i) => (i === c.findIndex((x) => !x.vendor.trim()) ? { vendor: v.vendor, email: '' } : r))
                                : [...c, { vendor: v.vendor, email: '' }],
                            )
                          }
                        >
                          {v.vendor}
                        </Button>
                      ))}
                  </div>
                )}
                <div className="grid gap-2">
                  {rows.map((r, i) => (
                    <div key={i} className="grid grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto] items-center gap-2">
                      <SuggestInput
                        value={r.vendor}
                        onChange={(v) => set(i, { vendor: v })}
                        options={(suppliers.data ?? []).filter((s) => !isInternalVendor(s.name)).map((s) => s.name)}
                        placeholder="Vendor name (pick from the list)"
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
                {result.needs_items && (
                  <div className="grid gap-2 rounded-md bg-warn-soft px-3 py-2 text-warn">
                    <p className="font-medium">{result.message ?? 'The vendors need to know what to price. Type the lines.'}</p>
                    <Textarea
                      rows={4}
                      autoFocus
                      value={itemsText}
                      onChange={(e) => setItemsText(e.target.value)}
                      placeholder={'One line each, quantity first:\n2 liner plates\n10 flange'}
                      className="bg-background text-foreground"
                    />
                    <div>
                      <Button size="xs" disabled={!itemsText.trim() || saveItems.isPending} onClick={() => saveItems.mutate()}>
                        Save the lines and make the drafts
                      </Button>
                    </div>
                  </div>
                )}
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
                    {(s.fix === 'add_vendor_contact' || s.needs_email || s.action || s.ask_a_manager) &&
                      (s.action ? (
                        <div className="flex flex-wrap items-center gap-2">
                          {!s.typed_email && (
                            <Input
                              aria-label={`Email for ${s.vendor}`}
                              type="email"
                              placeholder="name@vendor.com"
                              className="h-7 max-w-56 bg-background text-foreground"
                              value={newEmail[s.vendor] ?? ''}
                              onChange={(e) => setNewEmail((c) => ({ ...c, [s.vendor]: e.target.value }))}
                            />
                          )}
                          <Button
                            size="xs"
                            variant="outline"
                            disabled={addVendor.isPending || (!s.typed_email && !newEmail[s.vendor]?.includes('@'))}
                            onClick={() => addVendor.mutate(s)}
                          >
                            {s.action.label}
                          </Button>
                        </div>
                      ) : (
                        <p className="text-xs">
                          {s.ask_a_manager?.text ?? 'Only a manager can add a vendor to the vendor list. Ask a manager, then ask again.'}
                        </p>
                      ))}
                  </div>
                ))}
                {!result.needs_items && (
                  <p className="text-xs text-muted-foreground">
                    {result.message ?? 'The drafts are in Email, waiting for your OK. Nothing was sent.'}
                  </p>
                )}
              </div>
            )}
            <DialogFooter>
              {/* The corner X already closes it: a second Close is shown only when it is the one thing left to press. */}
              {!(result && !result.needs_items && result.drafted.length > 0) && (
                <Button variant="ghost" onClick={() => setOpen(false)}>
                  {result ? 'Close' : 'Cancel'}
                </Button>
              )}
              {result && !result.needs_items && result.drafted.length > 0 && (
                <Button onClick={() => router.push('/inbox')}>Review and send</Button>
              )}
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

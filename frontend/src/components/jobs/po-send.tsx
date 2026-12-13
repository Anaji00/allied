'use client';

import { useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { toast } from 'sonner';
import { Loader2 } from 'lucide-react';
import { Field } from '@/components/data/filters';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { authFetch } from '@/lib/api';
import { ask } from '@/lib/ask';

async function call<T>(path: string, body: unknown): Promise<T> {
  const res = await authFetch(`/api/v1/purchase-orders${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  const out = await res.json().catch(() => null);
  if (!res.ok) throw new Error(typeof out?.detail === 'string' ? out.detail : `That didn’t work (${res.status}).`);
  return out as T;
}

type Preview = { sent: boolean; draft?: { to?: string | string[]; subject?: string; action_id?: string | number }; status?: string };

/** One step: shows who it goes to and the subject, asks once, and sends. The outbound check still runs on the server. */
export function SendPoButton({
  poId,
  vendor,
  disabled,
  title,
  onDone,
}: {
  poId: number | string;
  vendor: string;
  disabled?: boolean;
  title?: string;
  onDone: () => void;
}) {
  const send = useMutation({
    mutationFn: async () => {
      const p = await call<Preview>(`/${poId}/send`, {});
      const to = Array.isArray(p.draft?.to) ? p.draft?.to.join(', ') : p.draft?.to;
      const yes = await ask(
        `Send this purchase order to ${vendor}${to ? ` (${to})` : ''}?${p.draft?.subject ? ` Subject: ${p.draft.subject}.` : ''}`,
        {
          yes: 'Yes, send it',
        },
      );
      if (!yes) return false;
      const out = await call<{ outcome?: string; sent?: boolean; message?: string; status?: string }>(`/${poId}/send`, {
        confirm: true,
        action_id: p.draft?.action_id,
      });
      // Only the server's own word counts: "Sent" is said only when a mail really went.
      return out.outcome === 'sent' || (out.outcome == null && out.sent === true)
        ? true
        : (out.message ?? `It is now: ${out.status ?? 'not sent'}.`);
    },
    onSuccess: (sent) => {
      if (sent === true) toast.success('Sent to the vendor');
      else if (typeof sent === 'string') toast.info('Queued, not sent yet', { description: sent });
      onDone();
    },
    onError: (e: Error) => toast.error('Nothing was sent', { description: e.message }),
  });
  return (
    <Button size="xs" disabled={disabled || send.isPending} title={title} onClick={() => send.mutate()}>
      {send.isPending && <Loader2 className="animate-spin" />}
      Send the purchase order
    </Button>
  );
}

const HOW: [string, string][] = [
  ['email', 'By email'],
  ['phone', 'By phone'],
  ['portal', 'On their portal'],
  ['other', 'Some other way'],
];

/** "I already sent this myself": asks how, and the day if it was earlier. Nothing is emailed. */
export function MarkSentButton({ poId, onDone }: { poId: number | string; onDone: () => void }) {
  const [open, setOpen] = useState(false);
  const [how, setHow] = useState('email');
  const [when, setWhen] = useState('');
  const [note, setNote] = useState('');
  const save = useMutation({
    mutationFn: () => call(`/${poId}/mark-sent`, { how, when: when || null, note }),
    onSuccess: () => {
      toast.success('Recorded as sent', { description: 'Nothing was emailed.' });
      setOpen(false);
      onDone();
    },
    onError: (e: Error) => toast.error('That didn’t save', { description: e.message }),
  });
  return (
    <>
      <Button size="xs" variant="ghost" onClick={() => setOpen(true)}>
        I already sent it myself
      </Button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>I already sent this purchase order</DialogTitle>
            <DialogDescription>This only records it. Nothing is emailed from here.</DialogDescription>
          </DialogHeader>
          <div className="grid gap-3">
            <Field label="How did you send it?">
              <div className="flex flex-wrap gap-3 text-[13px]">
                {HOW.map(([v, l]) => (
                  <label key={v} className="flex items-center gap-1.5">
                    <input type="radio" name={`how-${poId}`} checked={how === v} onChange={() => setHow(v)} /> {l}
                  </label>
                ))}
              </div>
            </Field>
            <Field label="Which day?" hint="Leave blank for today.">
              <Input type="date" value={when} max={new Date().toISOString().slice(0, 10)} onChange={(e) => setWhen(e.target.value)} />
            </Field>
            <Field label="Note (optional)">
              <Input value={note} maxLength={300} onChange={(e) => setNote(e.target.value)} />
            </Field>
          </div>
          <DialogFooter>
            <Button variant="ghost" onClick={() => setOpen(false)}>
              Cancel
            </Button>
            <Button disabled={save.isPending} onClick={() => save.mutate()}>
              {save.isPending && <Loader2 className="animate-spin" />}
              Record it
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}

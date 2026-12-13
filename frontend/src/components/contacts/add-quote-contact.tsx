'use client';

import { useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import { Loader2 } from 'lucide-react';
import { Field } from '@/components/data/filters';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { authFetch } from '@/lib/api';

export type AddQuoteContact = {
  label: string;
  method: string;
  path: string;
  body?: Record<string, unknown>;
  locked_reason?: string | null;
};

/** The one button for "nobody to send quotes to": a name and an email, saved as the company's quote contact. Managers only. */
export function AddQuoteContactButton({ action, company }: { action: AddQuoteContact; company: string }) {
  const client = useQueryClient();
  const [open, setOpen] = useState(false);
  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [busy, setBusy] = useState(false);
  if (action.locked_reason) return <span className="text-xs text-muted-foreground">{action.locked_reason}</span>;
  async function save() {
    setBusy(true);
    // The server previews first, then saves only when asked again with its version. Say success only after the saving call.
    const post = async (extra: Record<string, unknown>) => {
      const res = await authFetch(action.path, {
        method: action.method,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...(action.body ?? {}), name: name.trim(), email: email.trim(), ...extra }),
      }).catch(() => null);
      const d = (await res?.json().catch(() => null)) as { detail?: unknown; added?: boolean; version?: string } | null;
      if (!res?.ok) throw new Error(typeof d?.detail === 'string' ? d.detail : 'That did not save.');
      return d ?? {};
    };
    try {
      let out = await post({});
      if (!out.added) out = await post({ confirm: true, version: out.version });
      if (!out.added) throw new Error('It was not saved. Try again.');
    } catch (e) {
      setBusy(false);
      return toast.error('The contact was not added', { description: (e as Error).message });
    }
    setBusy(false);
    toast.success(`${name.trim()} is now the quote contact for ${company}`);
    setOpen(false);
    setName('');
    setEmail('');
    void client.invalidateQueries({ queryKey: ['contacts'] });
    void client.invalidateQueries({ queryKey: ['accounts'] });
    void client.invalidateQueries({ queryKey: ['people'] });
  }
  return (
    <>
      <button type="button" className="underline underline-offset-2" onClick={() => setOpen(true)}>
        {action.label || 'Add a quote contact'}
      </button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>Who answers quotes at {company}?</DialogTitle>
            <DialogDescription>They become the person “Email them” writes to. Nothing is sent.</DialogDescription>
          </DialogHeader>
          <div className="grid gap-3">
            <Field label="Name">
              <Input value={name} autoFocus onChange={(e) => setName(e.target.value)} />
            </Field>
            <Field label="Email">
              <Input type="email" value={email} onChange={(e) => setEmail(e.target.value)} />
            </Field>
          </div>
          <DialogFooter>
            <Button variant="ghost" onClick={() => setOpen(false)}>
              Cancel
            </Button>
            <Button disabled={busy || !name.trim() || !email.trim()} onClick={() => void save()}>
              {busy && <Loader2 className="animate-spin" />}
              Add the contact
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}

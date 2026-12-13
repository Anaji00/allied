'use client';

import { useState } from 'react';
import { Field } from '@/components/data/filters';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';

/** A purchase order with no email on file: type the address once. The server checks it, saves it to the vendor list, then approves and sends. */
export function PoEmailDialog({
  vendor,
  why,
  onSend,
  onClose,
}: {
  vendor?: string | null;
  why?: string;
  /** Returns the server's plain refusal to show here, or null when it went through (the caller closes the dialog). */
  onSend: (email: string) => Promise<string | null> | string | null | void;
  onClose: () => void;
}) {
  const [email, setEmail] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const send = async () => {
    setBusy(true);
    setError(null);
    const out = await onSend(email.trim());
    setBusy(false);
    if (typeof out === 'string') setError(out);
  };
  const ok = /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim());
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="grid-cols-[minmax(0,1fr)] sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Who should the order go to{vendor ? ` at ${vendor}` : ''}?</DialogTitle>
          <DialogDescription>
            {why || 'There is no email address on file for them.'} It is saved to the vendor list for next time.
          </DialogDescription>
        </DialogHeader>
        <Field label="Their email address">
          <Input
            type="email"
            autoFocus
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && ok && !busy) void send();
            }}
          />
        </Field>
        {error && (
          <p role="alert" className="text-sm text-bad">
            {error}
          </p>
        )}
        <DialogFooter>
          <Button variant="ghost" onClick={onClose}>
            Not yet
          </Button>
          <Button disabled={!ok || busy} onClick={() => void send()}>
            Save, approve and send
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

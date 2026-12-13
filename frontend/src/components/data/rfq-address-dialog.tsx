'use client';

import { useState } from 'react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { authFetch } from '@/lib/api';
import { sourceWords } from '@/lib/source-words';

/** "Who should the reply go to?": types the customer's address once on the quote request, then carries on with what was being done. */
export function RfqAddressDialog({
  rfqId,
  message,
  hint,
  suggestion,
  onSaved,
  onClose,
}: {
  rfqId: string;
  message?: string;
  /** A saved address to offer: filled in, so one press is enough. */
  hint?: { email?: string; email_source?: string } | null;
  /** An address from an unconfirmed request: shown as a question; one press puts it in the box, then Save. */
  suggestion?: { email?: string; email_source?: string } | null;
  onSaved: () => void;
  onClose: () => void;
}) {
  const [email, setEmail] = useState(hint?.email ?? '');
  const [busy, setBusy] = useState(false);
  async function save() {
    setBusy(true);
    const res = await authFetch(`/api/v1/records/rfq/${encodeURIComponent(rfqId)}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ field: 'contact_email', text: email.trim() }),
    }).catch(() => null);
    setBusy(false);
    if (!res?.ok) {
      const d = await res?.json().catch(() => null);
      return toast.error('The address was not saved', { description: typeof d?.detail === 'string' ? d.detail : undefined });
    }
    onSaved();
  }
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Who should the reply go to?</DialogTitle>
          <DialogDescription>
            {message || 'No customer address is on file. Type it once; the reply is then drafted. Nothing is sent.'}
          </DialogDescription>
        </DialogHeader>
        {!hint?.email && suggestion?.email && email !== suggestion.email && (
          <p className="text-xs text-muted-foreground">
            Use {suggestion.email}? It came from {sourceWords(suggestion.email_source) || 'another request'}, which nobody has confirmed.{' '}
            <button type="button" className="underline underline-offset-2" onClick={() => setEmail(suggestion.email!)}>
              Use this
            </button>
          </p>
        )}
        <Input
          type="email"
          autoFocus
          placeholder="name@customer.com"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && email.includes('@') && !busy) void save();
          }}
        />
        <DialogFooter>
          <Button variant="ghost" onClick={onClose}>
            Not now
          </Button>
          <Button disabled={busy || !email.includes('@')} onClick={() => void save()}>
            Save and draft the reply
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

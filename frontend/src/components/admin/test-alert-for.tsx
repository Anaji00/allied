'use client';

import { useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { toast } from 'sonner';
import { Loader2 } from 'lucide-react';
import { Field } from '@/components/data/filters';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { useAuth } from '@/context/AuthContext';
import { authFetch } from '@/lib/api';

/** For managers: send one test alert to a named person, to see that alerts reach them. It is only a test message. */
export function TestAlertFor() {
  const { hasRole } = useAuth();
  const [open, setOpen] = useState(false);
  const [email, setEmail] = useState('');
  const send = useMutation({
    mutationFn: async () => {
      const res = await authFetch('/api/v1/alerts/test-for', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email: email.trim() }),
      });
      const body = (await res.json().catch(() => null)) as { detail?: unknown; to?: string } | null;
      if (!res.ok) throw new Error(typeof body?.detail === 'string' ? body.detail : `That didn’t work (${res.status}).`);
      return body;
    },
    onSuccess: (r) => {
      toast.success('Test alert sent', { description: r?.to ? `To ${r.to}.` : undefined });
      setOpen(false);
    },
    onError: (e) => toast.error('The test alert was not sent', { description: e.message }),
  });
  if (!hasRole('MANAGER')) return null;
  return (
    <>
      <Button size="sm" variant="outline" onClick={() => setOpen(true)}>
        Send a test alert to someone
      </Button>
      {open && (
        <Dialog open onOpenChange={(o) => !o && setOpen(false)}>
          <DialogContent className="sm:max-w-md">
            <DialogHeader>
              <DialogTitle>Send a test alert to someone</DialogTitle>
              <DialogDescription>
                It is a plain test message, so you can check alerts reach them. It does not touch any job.
              </DialogDescription>
            </DialogHeader>
            <Field label="Their email">
              <Input type="email" value={email} onChange={(e) => setEmail(e.target.value)} />
            </Field>
            <DialogFooter>
              <Button variant="ghost" onClick={() => setOpen(false)}>
                Cancel
              </Button>
              <Button disabled={!email.trim() || send.isPending} onClick={() => send.mutate()}>
                {send.isPending && <Loader2 className="animate-spin" />} Send the test
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      )}
    </>
  );
}

'use client';

import { useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { toast } from 'sonner';
import { Loader2 } from 'lucide-react';
import { Field, NativeSelect } from '@/components/data/filters';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Textarea } from '@/components/ui/textarea';
import { authFetch } from '@/lib/api';

const KINDS: [string, string][] = [
  ['', 'Work it out from their reply'],
  ['shipped', 'They say it shipped'],
  ['new_date', 'They gave a new date'],
  ['slipping', 'They say it is slipping'],
  ['needs_info', 'They need something from us'],
  ['photos', 'They sent photos'],
  ['proforma', 'They sent a proforma invoice'],
  ['other', 'Something else'],
];

/** Writes a reply to the vendor from the dates on record. It is a draft: no prices, nothing is sent until a person approves it in Email. */
export function VendorReplyDraft({ jobId }: { jobId: number | string }) {
  const [open, setOpen] = useState(false);
  const [kind, setKind] = useState('');
  const [reply, setReply] = useState('');
  const [question, setQuestion] = useState('');
  const make = useMutation({
    mutationFn: async () => {
      const res = await authFetch('/api/v1/ai/vendor-reply-draft', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          vendor_job_id: Number(jobId),
          ...(kind ? { kind } : {}),
          ...(reply.trim() ? { reply_text: reply.trim() } : {}),
          ...(question.trim() ? { question: question.trim() } : {}),
        }),
      });
      const body = (await res.json().catch(() => null)) as { detail?: unknown; to?: string; subject?: string } | null;
      if (res.status === 404 && typeof body?.detail !== 'string') throw new Error('This isn’t switched on yet. Tell your administrator.');
      if (!res.ok) throw new Error(typeof body?.detail === 'string' ? body.detail : `That didn’t work (${res.status}).`);
      return body;
    },
    onSuccess: (r) => {
      toast.success('Reply to the vendor is drafted', {
        description: `${r?.to ? `To ${r.to}. ` : ''}It is in Email, waiting for your OK. Nothing was sent.`,
      });
      setOpen(false);
    },
    onError: (e) => toast.error('The reply was not drafted', { description: e.message }),
  });
  return (
    <>
      <Button size="sm" variant="outline" className="justify-self-start" onClick={() => setOpen(true)}>
        Draft a reply to the vendor
      </Button>
      {open && (
        <Dialog open onOpenChange={(o) => !o && setOpen(false)}>
          <DialogContent className="sm:max-w-md">
            <DialogHeader>
              <DialogTitle>Draft a reply to the vendor</DialogTitle>
              <DialogDescription>
                Written from the dates on record. It never names a price. You read it and send it from Email.
              </DialogDescription>
            </DialogHeader>
            <Field label="What did they say?">
              <NativeSelect value={kind} onChange={(e) => setKind(e.target.value)}>
                {KINDS.map(([v, l]) => (
                  <option key={v} value={v}>
                    {l}
                  </option>
                ))}
              </NativeSelect>
            </Field>
            <Field label="Paste their reply (optional)">
              <Textarea rows={4} value={reply} onChange={(e) => setReply(e.target.value)} />
            </Field>
            <Field label="Their question, if any (optional)">
              <Textarea rows={2} value={question} onChange={(e) => setQuestion(e.target.value)} />
            </Field>
            <DialogFooter>
              <Button variant="ghost" onClick={() => setOpen(false)}>
                Cancel
              </Button>
              <Button disabled={make.isPending} onClick={() => make.mutate()}>
                {make.isPending && <Loader2 className="animate-spin" />} Make the draft
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      )}
    </>
  );
}

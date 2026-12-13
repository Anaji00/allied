'use client';

import { useState } from 'react';
import { useRouter } from 'next/navigation';
import { useMutation } from '@tanstack/react-query';
import { toast } from 'sonner';
import { Loader2 } from 'lucide-react';
import { Field, NativeSelect } from '@/components/data/filters';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Textarea } from '@/components/ui/textarea';
import { InlineAiBar } from '@/components/ai/inline-ai-bar';
import { useAuth } from '@/context/AuthContext';
import { authFetch } from '@/lib/api';

const KINDS: [string, string][] = [
  ['', 'Work it out from their reply (or chase them if there is none)'],
  ['shipped', 'They say it shipped'],
  ['new_date', 'They gave a new date'],
  ['slipping', 'They say it is slipping'],
  ['needs_info', 'They need something from us'],
  ['photos', 'They sent photos'],
  ['proforma', 'They sent a proforma invoice (a bill before the work is done)'],
  ['other', 'Something else'],
];

/** Writes a reply to the vendor from the dates on record. It is a draft: no prices, nothing is sent until a person approves it in Email. */
export function VendorReplyDraft({ jobId, vendor }: { jobId: number | string; vendor?: string }) {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [kind, setKind] = useState('');
  const [reply, setReply] = useState('');
  const [question, setQuestion] = useState('');
  const [email, setEmail] = useState('');
  const { hasRole } = useAuth();
  const [vendorId, setVendorId] = useState<string | null>(null);
  const [needs, setNeeds] = useState<{ vendor_id?: string; vendor_name: string; email?: string | null; reason: string }[] | null>(null);
  const addEmail = useMutation({
    mutationFn: async () => {
      // The vendor list is the only place a vendor's address lives: a manager changes it there.
      if (!vendorId) throw new Error('This vendor is not on the vendor list yet. Ask a manager to add it.');
      const res = await authFetch(`/api/v1/records/vendor/${encodeURIComponent(vendorId)}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ field: 'email', text: email.trim() }),
      });
      const out = (await res.json().catch(() => null)) as { detail?: unknown } | null;
      if (!res.ok) throw new Error(typeof out?.detail === 'string' ? out.detail : `That didn’t save (${res.status}).`);
    },
    onSuccess: () => {
      toast.success(`${vendor} now has an email address`);
      make.mutate();
    },
    onError: (e) => toast.error('The address was not saved', { description: e.message }),
  });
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
      const body = (await res.json().catch(() => null)) as {
        detail?: unknown;
        to?: string;
        subject?: string;
        drafted?: boolean;
        already_waiting?: boolean;
        message?: string;
        needs_address?: boolean;
        vendor_id?: string | number | null;
        can_save?: boolean;
        suggestions?: { vendor_id?: string; vendor_name: string; email?: string | null; reason: string }[];
      } | null;
      if (res.status === 404 && typeof body?.detail !== 'string')
        throw new Error('This isn’t turned on yet. Ask whoever looks after the app.');
      if (!res.ok) throw new Error(typeof body?.detail === 'string' ? body.detail : `That didn’t work (${res.status}).`);
      return body;
    },
    onSuccess: (r) => {
      // A draft to this vendor is already waiting: say so and point at it, never make a second one.
      if (r?.already_waiting) {
        toast.info('A draft to this vendor is already waiting', {
          description: r.message,
          action: { label: 'Review it', onClick: () => router.push('/secretary/mail?tab=drafts') },
        });
        setOpen(false);
        return;
      }
      // No address on file: the server answers 200 with who this might be, instead of an error.
      if (r?.needs_address) {
        setNeeds(r.suggestions ?? []);
        setVendorId(r.vendor_id != null ? String(r.vendor_id) : null);
        return;
      }
      setNeeds(null);
      toast.success('Reply to the vendor is drafted', {
        description: `${r?.to ? `To ${r.to}. ` : ''}It is in Email, waiting for your OK. Nothing was sent.`,
      });
      setOpen(false);
    },
    onError: (e) => {
      // Nothing to send to: the fix is an address, so ask for it here instead of sending the person to another screen.
      if (!/no email address/i.test(e.message)) toast.error('The reply was not drafted', { description: e.message });
    },
  });
  const needsEmail = needs !== null || (make.isError && /no email address/i.test(make.error.message));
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
              {reply.trim().length >= 4 && <InlineAiBar text={reply} onChange={setReply} mode="incoming" />}
            </Field>
            <Field label="Their question, if any (optional)">
              <Textarea rows={2} value={question} onChange={(e) => setQuestion(e.target.value)} />
            </Field>
            {needsEmail && (
              <div className="grid gap-2 rounded-md bg-warn-soft p-3 text-[13px]">
                <p className="text-warn">
                  There is no email address for {vendor ?? 'this vendor'} yet. Type it here and the draft is made.
                </p>
                {(needs ?? []).length > 0 && (
                  <div className="grid gap-1">
                    <p className="text-xs">Is this the same company? Pick one to use its address:</p>
                    {needs!.map((m) => (
                      <button
                        key={`${m.vendor_id ?? m.vendor_name}`}
                        type="button"
                        disabled={!m.email}
                        className="rounded-md border px-2 py-1 text-left text-xs hover:bg-muted disabled:opacity-60"
                        onClick={() => setEmail(m.email ?? '')}
                      >
                        {m.vendor_name} {m.email ? `(${m.email})` : '(no address)'} · {m.reason}
                      </button>
                    ))}
                  </div>
                )}
                {!(hasRole('MANAGER') && vendorId) ? (
                  <div className="grid gap-1.5">
                    <p className="text-xs">Ask a manager to add this address to the vendor list, then press Make the draft again.</p>
                    <Button
                      size="xs"
                      variant="outline"
                      className="justify-self-start"
                      onClick={() => {
                        void navigator.clipboard?.writeText(
                          `Please add an email address for ${vendor ?? 'this vendor'} to the vendor list.`,
                        );
                        toast.success('Copied. Paste it into a message to a manager.');
                      }}
                    >
                      Copy a message for a manager
                    </Button>
                  </div>
                ) : (
                  <div className="flex gap-2">
                    <input
                      type="email"
                      aria-label="The vendor’s email address"
                      className="h-10 min-w-0 flex-1 rounded-md border bg-background px-2 text-sm"
                      value={email}
                      onChange={(e) => setEmail(e.target.value)}
                    />
                    <Button disabled={!vendor || !email.includes('@') || addEmail.isPending} onClick={() => addEmail.mutate()}>
                      {addEmail.isPending && <Loader2 className="animate-spin" />} Save and make the draft
                    </Button>
                  </div>
                )}
              </div>
            )}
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

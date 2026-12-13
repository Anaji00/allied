'use client';

import { useRouter } from 'next/navigation';
import { useState } from 'react';
import { useMutation, useQuery } from '@tanstack/react-query';
import { toast } from 'sonner';
import { Loader2 } from 'lucide-react';
import { Field } from '@/components/data/filters';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Textarea } from '@/components/ui/textarea';
import { useAuth } from '@/context/AuthContext';
import { authFetch } from '@/lib/api';
import { day } from '@/lib/format';
import { T } from '@/components/t';

type Ask = {
  vendor_job_id: number;
  vendor: string;
  po_number?: string | null;
  description?: string | null;
  asked_at?: string | null;
  days_waiting?: number | null;
  vendor_wrote?: string | null;
  question?: string | null;
  question_needs_rewording?: boolean;
};
type Out = { total: number; items: Ask[]; note?: string };

/** Vendors who asked us something and have not had an answer. A reply is drafted for a person to check; nothing is sent. */
export function VendorAsks() {
  const { hasRole } = useAuth();
  const [replying, setReplying] = useState<Ask | null>(null);
  const [text, setText] = useState('');
  const router = useRouter();
  const q = useQuery({
    queryKey: ['follow-ups', 'vendor-asks'],
    enabled: hasRole('OPERATOR'),
    retry: false,
    refetchInterval: 120_000,
    queryFn: async () => {
      const res = await authFetch('/api/v1/follow-ups/vendor-asks?limit=100', { cache: 'no-store' }).catch(() => null);
      return res?.ok ? ((await res.json().catch(() => null)) as Out | null) : null;
    },
  });
  const make = useMutation({
    mutationFn: async (a: Ask) => {
      const res = await authFetch('/api/v1/ai/vendor-reply-draft', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ vendor_job_id: a.vendor_job_id, kind: 'needs_info', question: text.trim() }),
      });
      const body = (await res.json().catch(() => null)) as { detail?: unknown; already_waiting?: boolean; message?: string } | null;
      if (!res.ok) throw new Error(typeof body?.detail === 'string' ? body.detail : `That didn’t work (${res.status}).`);
      return body;
    },
    onSuccess: (r) => {
      if (r?.already_waiting) {
        toast.info('A draft to this vendor is already waiting', {
          description: r.message,
          action: { label: 'Review it', onClick: () => router.push('/secretary/mail?tab=drafts') },
        });
        setReplying(null);
        return;
      }
      toast.success('Reply drafted', { description: 'It is in Email, waiting for your OK. Nothing was sent.' });
      setReplying(null);
      void q.refetch();
    },
    onError: (e) => toast.error('The reply was not drafted', { description: e.message }),
  });
  if (!hasRole('OPERATOR') || !q.data || q.data.items.length === 0) return null;
  return (
    <section className="grid gap-2 rounded-lg border bg-card p-4" aria-label="Vendors waiting for an answer">
      <h2 className="text-sm font-semibold">
        Vendors waiting for an answer <span className="font-normal text-muted-foreground">({q.data.items.length})</span>
      </h2>
      <ul className="grid divide-y rounded-md border text-[13px]">
        {q.data.items.map((a) => (
          <li key={a.vendor_job_id} className="grid gap-1 px-3 py-2">
            <div className="flex flex-wrap items-baseline gap-x-3">
              <span className="font-medium">{a.vendor}</span>
              {a.po_number && <span className="text-xs text-muted-foreground">PO {a.po_number}</span>}
              {a.description && <span className="text-xs text-muted-foreground">{a.description}</span>}
              <span className="ml-auto text-xs text-muted-foreground">
                {a.asked_at ? `asked ${day(a.asked_at)}` : ''}
                {a.days_waiting != null ? ` · waiting ${a.days_waiting} day${a.days_waiting === 1 ? '' : 's'}` : ''}
              </span>
              <Button
                size="xs"
                variant="outline"
                onClick={() => {
                  setReplying(a);
                  setText(a.question ?? '');
                }}
              >
                <T>Draft a reply</T>
              </Button>
            </div>
            {a.question && <p>{a.question}</p>}
            {a.vendor_wrote && (
              <details className="text-xs text-muted-foreground">
                <summary className="cursor-pointer">What the vendor wrote</summary>
                <p className="mt-1 whitespace-pre-line">{a.vendor_wrote}</p>
              </details>
            )}
          </li>
        ))}
      </ul>
      {q.data.note && <p className="text-xs text-muted-foreground">{q.data.note}</p>}
      {replying && (
        <Dialog open onOpenChange={(o) => !o && setReplying(null)}>
          <DialogContent className="sm:max-w-md">
            <DialogHeader>
              <DialogTitle>Answer {replying.vendor}</DialogTitle>
              <DialogDescription>
                A reply is written for you to check. It goes to Email as a draft. Nothing is sent from here.
              </DialogDescription>
            </DialogHeader>
            {replying.question_needs_rewording && (
              <p className="rounded-md bg-warn-soft px-3 py-2 text-xs text-warn">
                Their message had a figure in it (an amount, a percentage or an order number), so write the question in your own words. The
                draft refuses figures.
              </p>
            )}
            <Field label="What they asked, in your own words">
              <Textarea rows={3} value={text} onChange={(e) => setText(e.target.value)} />
            </Field>
            <DialogFooter>
              <Button variant="ghost" onClick={() => setReplying(null)}>
                <T>Cancel</T>
              </Button>
              <Button disabled={!text.trim() || make.isPending} onClick={() => make.mutate(replying)}>
                {make.isPending && <Loader2 className="animate-spin" />} Make the draft
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      )}
    </section>
  );
}

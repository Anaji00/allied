'use client';

import { useState } from 'react';
import Link from 'next/link';
import { useMutation } from '@tanstack/react-query';
import { toast } from 'sonner';
import { Loader2 } from 'lucide-react';
import { Field } from '@/components/data/filters';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { useAuth } from '@/context/AuthContext';
import { authFetch } from '@/lib/api';
import type { Lead } from './api';

type Candidate = { id: string; name: string; kind?: string; matched_by?: string };
type Done = { account: { id: string; name: string }; lead: { id: number; status: string }; created: boolean; linked_existing: boolean };
class Duplicate extends Error {
  constructor(
    message: string,
    public candidates: Candidate[],
  ) {
    super(message);
  }
}

async function call(leadId: number, body: Record<string, unknown>): Promise<Done> {
  const res = await authFetch(`/api/v1/leads/${leadId}/make-customer`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  const out = (await res.json().catch(() => null)) as (Done & { detail?: unknown }) | null;
  if (res.status === 409 && out?.detail && typeof out.detail === 'object') {
    const d = out.detail as { message?: string; duplicate_candidates?: Candidate[] };
    if (d.duplicate_candidates?.length)
      throw new Duplicate(d.message ?? 'This looks like a customer you already have.', d.duplicate_candidates);
  }
  if (!res.ok) {
    const d = out?.detail;
    const text =
      typeof d === 'string' ? d : d && typeof d === 'object' && 'message' in d ? String((d as { message: unknown }).message) : '';
    throw new Error(text || `That didn’t work (${res.status}).`);
  }
  return out as Done;
}

/** Turn a lead into a customer on the master list, or link it to the customer it already is. It never sends anything, and the lead is kept. */
export function MakeCustomer({ lead, onDone }: { lead: Lead; onDone: () => void }) {
  const { hasRole } = useAuth();
  const [open, setOpen] = useState(false);
  const [sage, setSage] = useState('');
  const [won, setWon] = useState(false);
  const [dupes, setDupes] = useState<{ message: string; list: Candidate[] } | null>(null);
  const [reason, setReason] = useState('');
  const [done, setDone] = useState<Done | null>(null);
  const run = useMutation({
    mutationFn: (extra: Record<string, unknown>) =>
      call(lead.id, { ...(sage.trim() ? { sage_customer_id: sage.trim() } : {}), ...(won ? { mark_won: true } : {}), ...extra }),
    onSuccess: (r) => {
      setDone(r);
      setDupes(null);
      onDone();
    },
    onError: (e) => {
      if (e instanceof Duplicate) setDupes({ message: e.message, list: e.candidates });
      else toast.error('Nothing was changed', { description: e.message });
    },
  });
  if (!hasRole('OPERATOR')) return null;
  const close = () => {
    setOpen(false);
    setDupes(null);
    setDone(null);
    setReason('');
  };
  return (
    <>
      <Button size="sm" variant="outline" onClick={() => setOpen(true)}>
        Make a customer
      </Button>
      {open && (
        <Dialog open onOpenChange={(o) => !o && close()}>
          <DialogContent className="sm:max-w-md">
            <DialogHeader>
              <DialogTitle>Make {lead.company || lead.name} a customer</DialogTitle>
              <DialogDescription>
                This adds the company to your customer list, with this lead’s contact as a person. The lead stays. Nothing is sent and
                nothing is written to Sage.
              </DialogDescription>
            </DialogHeader>
            {done ? (
              <div className="grid gap-2 text-[13px]">
                <p className="text-ok">
                  {done.created ? `${done.account.name} is now a customer.` : `Linked to ${done.account.name}, which you already had.`}
                </p>
                <Link href={`/contacts/${encodeURIComponent(done.account.id)}`} className="underline underline-offset-2">
                  Open the company page
                </Link>
              </div>
            ) : dupes ? (
              <div className="grid gap-3 text-[13px]">
                <p className="rounded-md bg-warn-soft px-3 py-2 text-warn">{dupes.message}</p>
                <ul className="grid gap-2">
                  {dupes.list.map((c) => (
                    <li key={c.id} className="flex flex-wrap items-center gap-2 rounded-md border p-2">
                      <span className="font-medium">{c.name}</span>
                      {c.matched_by && <span className="text-xs text-muted-foreground">same {c.matched_by}</span>}
                      <Button size="xs" className="ml-auto" disabled={run.isPending} onClick={() => run.mutate({ account_id: c.id })}>
                        It is this one
                      </Button>
                    </li>
                  ))}
                </ul>
                {hasRole('MANAGER') && (
                  <div className="grid gap-1 border-t pt-2">
                    <Field label="Not any of these? Say why, then add it as a new company (managers only)">
                      <Input value={reason} onChange={(e) => setReason(e.target.value)} />
                    </Field>
                    <div>
                      <Button
                        size="xs"
                        variant="outline"
                        disabled={reason.trim().length < 4 || run.isPending}
                        onClick={() => run.mutate({ force_new: true, reason: reason.trim() })}
                      >
                        Add it as a new company
                      </Button>
                    </div>
                  </div>
                )}
              </div>
            ) : (
              <div className="grid gap-3">
                <Field label="Their customer number in Sage (optional, only stored)">
                  <Input value={sage} maxLength={20} onChange={(e) => setSage(e.target.value)} />
                </Field>
                <label className="flex items-center gap-2 text-[13px]">
                  <input type="checkbox" checked={won} onChange={(e) => setWon(e.target.checked)} /> Also mark this lead as Won
                </label>
              </div>
            )}
            <DialogFooter>
              <Button variant="ghost" onClick={close}>
                {done ? 'Close' : 'Cancel'}
              </Button>
              {!done && !dupes && (
                <Button disabled={run.isPending} onClick={() => run.mutate({})}>
                  {run.isPending && <Loader2 className="animate-spin" />} Make the customer
                </Button>
              )}
            </DialogFooter>
          </DialogContent>
        </Dialog>
      )}
    </>
  );
}

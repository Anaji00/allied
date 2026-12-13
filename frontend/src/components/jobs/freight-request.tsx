'use client';

import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import { authFetch } from '@/lib/api';
import type { ChecklistAction } from './job-types';

/** Asks the freight forwarder for a price. Makes a draft with weights only (no prices, no customer, no vendor name); a manager approves it. Nothing is sent. */
export function FreightRequest({ action, onDone }: { action: ChecklistAction; onDone: () => void }) {
  const [open, setOpen] = useState(false);
  const [to, setTo] = useState('');
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const forwarders = useQuery({
    queryKey: ['contacts', 'carrier', 'picker'],
    enabled: open,
    retry: false,
    queryFn: async () => {
      const res = await authFetch('/api/v1/contacts?kind=carrier&q=&limit=50&sort=name', { cache: 'no-store' }).catch(() => null);
      const body = res?.ok ? ((await res.json().catch(() => null)) as { items?: { name: string; email?: string | null }[] } | null) : null;
      return (body?.items ?? []).filter((c) => c.email);
    },
  });
  const [problem, setProblem] = useState<string | null>(null);
  async function draft() {
    if (!action.path) return;
    setBusy(true);
    setProblem(null);
    const res = await authFetch(action.path, {
      method: action.method || 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...(action.body ?? {}), to: to.trim(), ...(note.trim() ? { note: note.trim() } : {}) }),
    }).catch(() => null);
    const out = (await res?.json().catch(() => null)) as { detail?: unknown; message?: string } | null;
    setBusy(false);
    if (!res?.ok) return setProblem(typeof out?.detail === 'string' ? out.detail : 'The request was not drafted. Try again.');
    toast.success('Freight request drafted', { description: out?.message ?? 'It waits in Email for a manager’s OK. Nothing was sent.' });
    setOpen(false);
    setTo('');
    setNote('');
    onDone();
  }
  return (
    <>
      <Button size="xs" variant="outline" onClick={() => setOpen(true)}>
        {action.label || 'Ask the forwarder for freight'}
      </Button>
      {open && (
        <Dialog open onOpenChange={(o) => !o && setOpen(false)}>
          <DialogContent className="grid-cols-[minmax(0,1fr)] sm:max-w-md">
            <DialogHeader>
              <DialogTitle>Ask the forwarder for a freight price</DialogTitle>
              <DialogDescription>
                The draft lists each item’s weight and size. It has no prices, no customer and no vendor name. Nothing is sent.
              </DialogDescription>
            </DialogHeader>
            {(forwarders.data?.length ?? 0) > 0 && (
              <select
                aria-label="Pick a forwarder"
                className="h-9 rounded-md border bg-background px-2 text-sm"
                value={forwarders.data!.find((c) => c.email === to)?.email ?? ''}
                onChange={(e) => e.target.value && setTo(e.target.value)}
              >
                <option value="">Pick a forwarder…</option>
                {forwarders.data!.map((c) => (
                  <option key={`${c.name}-${c.email}`} value={c.email!}>
                    {c.name} ({c.email})
                  </option>
                ))}
              </select>
            )}
            <Input type="email" autoFocus placeholder="forwarder@example.com" value={to} onChange={(e) => setTo(e.target.value)} />
            <Textarea rows={3} placeholder="Anything to add (optional)" value={note} onChange={(e) => setNote(e.target.value)} />
            <p className="-mt-1 text-xs text-muted-foreground">Sizes, weights, dates and places only: no prices or names.</p>
            {problem && (
              <p role="alert" className="text-sm text-warn">
                {problem}
              </p>
            )}
            <DialogFooter>
              <Button variant="ghost" onClick={() => setOpen(false)}>
                Not now
              </Button>
              <Button disabled={busy || !to.includes('@')} onClick={() => void draft()}>
                Draft the freight request
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      )}
    </>
  );
}

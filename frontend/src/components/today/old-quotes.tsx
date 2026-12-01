'use client';

import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import { Loader2 } from 'lucide-react';
import { Field } from '@/components/data/filters';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { useAuth } from '@/context/AuthContext';
import { authFetch } from '@/lib/api';
import { day, money } from '@/lib/format';

type Quote = {
  id: number;
  number: string;
  customer: string;
  contact_email?: string | null;
  quote_number?: string | null;
  sent_at?: string | null;
  age_days?: number | null;
  total?: string | null;
  last_follow_up_at?: string | null;
  outcome?: 'CHASE_DRAFTED' | 'CHASED' | 'KEPT' | 'CLOSED' | null;
  kept_until?: string | null;
};
type Out = { total: number; items: Quote[]; note?: string };

const OUTCOME: Record<string, string> = {
  CHASE_DRAFTED: 'Follow-up drafted, waiting for your OK',
  CHASED: 'Followed up',
  KEPT: 'Kept open',
  CLOSED: 'Closed',
};

async function post<T>(path: string, body: unknown): Promise<T> {
  const res = await authFetch(`/api/v1/quotes${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  const out = (await res.json().catch(() => null)) as (T & { detail?: unknown }) | null;
  if (!res.ok) throw new Error(typeof out?.detail === 'string' ? out.detail : `That didn’t work (${res.status}).`);
  return out as T;
}

/** Quotes sent to customers that nobody answered. For each one a person chooses: chase it (a draft to check), keep it open for a while, or close it. Never automatic. */
export function OldQuotes({ hideEmpty = false }: { hideEmpty?: boolean } = {}) {
  const { hasRole } = useAuth();
  const client = useQueryClient();
  const [days, setDays] = useState(30);
  const [asking, setAsking] = useState<{ q: Quote; what: 'keep' | 'close' } | null>(null);
  const [text, setText] = useState('');
  const [keepDays, setKeepDays] = useState('30');
  const list = useQuery({
    queryKey: ['quotes', 'open', days],
    enabled: hasRole('OPERATOR'),
    retry: false,
    queryFn: async () => {
      const res = await authFetch(`/api/v1/quotes/open?older_than_days=${days}`, { cache: 'no-store' }).catch(() => null);
      return res?.ok ? ((await res.json().catch(() => null)) as Out | null) : null;
    },
  });
  const refresh = () => void client.invalidateQueries({ queryKey: ['quotes', 'open'] });
  const chase = useMutation({
    mutationFn: (q: Quote) => post<{ to: string }>(`/${q.id}/chase`, {}),
    onSuccess: (r) => {
      toast.success('Follow-up drafted', { description: `To ${r.to}. It is in Email, waiting for your OK. Nothing was sent.` });
      refresh();
    },
    onError: (e) => toast.error('The follow-up was not drafted', { description: e.message }),
  });
  const decide = useMutation({
    mutationFn: () => {
      if (!asking) throw new Error('Nothing chosen.');
      return asking.what === 'keep'
        ? post(`/${asking.q.id}/keep`, {
            days: Math.min(180, Math.max(1, Number(keepDays) || 30)),
            ...(text.trim() ? { note: text.trim() } : {}),
          })
        : post(`/${asking.q.id}/close`, { reason: text.trim() });
    },
    onSuccess: () => {
      toast.success(asking?.what === 'keep' ? 'Kept open' : 'Closed');
      setAsking(null);
      setText('');
      refresh();
    },
    onError: (e) => toast.error('That didn’t save', { description: e.message }),
  });
  if (!hasRole('OPERATOR') || !list.data) return null;
  const items = list.data.items ?? [];
  if (hideEmpty && items.length === 0) return null;
  return (
    <section className="grid gap-2 rounded-lg border bg-card p-4" aria-label="Quotes with no answer">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="text-sm font-semibold">Quotes with no answer</h2>
        <label className="ml-auto flex items-center gap-1.5 text-xs text-muted-foreground">
          Older than
          <select
            className="h-7 rounded-md border bg-background px-1.5 text-xs"
            value={days}
            onChange={(e) => setDays(Number(e.target.value))}
            aria-label="Older than how many days"
          >
            {[14, 30, 60, 90].map((d) => (
              <option key={d} value={d}>
                {d} days
              </option>
            ))}
          </select>
        </label>
      </div>
      {items.length === 0 ? (
        <p className="text-[13px] text-muted-foreground">No quote has waited longer than {days} days without an answer.</p>
      ) : (
        <>
          <p className="text-xs text-muted-foreground">
            {items.length} quote{items.length === 1 ? '' : 's'}. For each, you choose: chase it, keep it open, or close it.
          </p>
          <ul className="grid divide-y rounded-md border text-[13px]">
            {items.map((q) => (
              <li key={q.id} className="grid gap-1 px-3 py-2">
                <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                  <span className="font-medium">{q.customer}</span>
                  <span className="text-xs text-muted-foreground">{q.quote_number ?? q.number}</span>
                  <span className="text-xs text-muted-foreground">
                    {q.age_days != null ? `${q.age_days} day${q.age_days === 1 ? '' : 's'} since it was sent` : ''}
                  </span>
                  {q.total != null && <span className="text-xs tabular-nums">{money(q.total)}</span>}
                  <span className="ml-auto flex flex-wrap gap-1.5">
                    <Button size="xs" disabled={chase.isPending || q.outcome === 'CHASE_DRAFTED'} onClick={() => chase.mutate(q)}>
                      {chase.isPending && chase.variables?.id === q.id && <Loader2 className="animate-spin" />} Chase
                    </Button>
                    <Button
                      size="xs"
                      variant="outline"
                      onClick={() => {
                        setAsking({ q, what: 'keep' });
                        setText('');
                      }}
                    >
                      Keep open
                    </Button>
                    <Button
                      size="xs"
                      variant="outline"
                      onClick={() => {
                        setAsking({ q, what: 'close' });
                        setText('');
                      }}
                    >
                      Close
                    </Button>
                  </span>
                </div>
                {(q.outcome || q.last_follow_up_at) && (
                  <p className="text-xs text-muted-foreground">
                    {q.outcome ? OUTCOME[q.outcome] : ''}
                    {q.outcome === 'KEPT' && q.kept_until ? ` until ${day(q.kept_until)}` : ''}
                    {q.last_follow_up_at ? `${q.outcome ? ' · ' : ''}last followed up ${day(q.last_follow_up_at)}` : ''}
                  </p>
                )}
              </li>
            ))}
          </ul>
        </>
      )}
      {asking && (
        <Dialog open onOpenChange={(o) => !o && setAsking(null)}>
          <DialogContent className="sm:max-w-md">
            <DialogHeader>
              <DialogTitle>{asking.what === 'keep' ? 'Keep this quote open' : 'Close this quote'}</DialogTitle>
              <DialogDescription>
                {asking.q.customer}, {asking.q.quote_number ?? asking.q.number}.{' '}
                {asking.what === 'keep'
                  ? 'It leaves this list for a while and comes back.'
                  : 'It is closed with the reason you give. You can see why later.'}
              </DialogDescription>
            </DialogHeader>
            {asking.what === 'keep' && (
              <Field label="For how many days (1 to 180)">
                <Input
                  inputMode="numeric"
                  className="w-28"
                  value={keepDays}
                  onChange={(e) => setKeepDays(e.target.value.replace(/\D/g, ''))}
                />
              </Field>
            )}
            <Field label={asking.what === 'keep' ? 'A note (optional)' : 'Why is it closed? (required)'}>
              <Input
                value={text}
                onChange={(e) => setText(e.target.value)}
                placeholder={asking.what === 'close' ? 'For example: customer went with someone else' : ''}
              />
            </Field>
            <DialogFooter>
              <Button variant="ghost" onClick={() => setAsking(null)}>
                Cancel
              </Button>
              <Button disabled={decide.isPending || (asking.what === 'close' && !text.trim())} onClick={() => decide.mutate()}>
                {decide.isPending && <Loader2 className="animate-spin" />} {asking.what === 'keep' ? 'Keep it open' : 'Close the quote'}
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      )}
    </section>
  );
}

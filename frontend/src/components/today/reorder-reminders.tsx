'use client';

import { CompanyLink } from '@/components/data/company-link';
import { useState } from 'react';
import { useMutation, useQuery } from '@tanstack/react-query';
import { toast } from 'sonner';
import { Loader2 } from 'lucide-react';
import { Field } from '@/components/data/filters';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { useAuth } from '@/context/AuthContext';
import { authFetch } from '@/lib/api';
import { day } from '@/lib/format';
import { T } from '@/components/t';

type Part = {
  equipment_tag?: string | null;
  component?: string | null;
  item?: string | null;
  days_remaining?: number | null;
  projected_date?: string | null;
  wear_pct?: number | null;
  basis?: string | null;
};
type Plant = { customer_id: number; customer: string; plant: string; soonest_days?: number | null; parts: Part[] };
type Out = { horizon_days: number; plants: Plant[]; total_parts: number; note?: string };

/** Parts at a customer's plant that will need replacing soon, plant by plant, and one press to draft a reminder to the customer. Nothing is sent. */
export function ReorderReminders() {
  const { hasRole } = useAuth();
  const [horizon, setHorizon] = useState(45);
  const [asking, setAsking] = useState<Plant | null>(null);
  const [to, setTo] = useState('');
  const q = useQuery({
    queryKey: ['reorder', 'due', horizon],
    enabled: hasRole('OPERATOR'),
    retry: false,
    queryFn: async () => {
      const res = await authFetch(`/api/v1/reorder-reminders/due?horizon_days=${horizon}`, { cache: 'no-store' }).catch(() => null);
      return res?.ok ? ((await res.json().catch(() => null)) as Out | null) : null;
    },
  });
  const make = useMutation({
    mutationFn: async (p: Plant) => {
      const res = await authFetch('/api/v1/reorder-reminders/draft', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ customer_id: p.customer_id, plant: p.plant, to: to.trim(), horizon_days: horizon }),
      });
      const body = (await res.json().catch(() => null)) as { detail?: unknown; to?: string } | null;
      if (!res.ok) throw new Error(typeof body?.detail === 'string' ? body.detail : `That didn’t work (${res.status}).`);
      return body;
    },
    onSuccess: () => {
      toast.success('Reminder drafted', { description: 'It is in Email, waiting for your OK. Nothing was sent.' });
      setAsking(null);
    },
    onError: (e) => toast.error('The reminder was not drafted', { description: e.message }),
  });
  if (!hasRole('OPERATOR') || !q.data) return null;
  const plants = q.data.plants ?? [];
  if (plants.length === 0 && horizon === 45 && !q.data.note) return null;
  return (
    <section className="grid gap-2 rounded-lg border bg-card p-4" aria-label="Parts to reorder soon">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="text-sm font-semibold">Parts to reorder soon</h2>
        <label className="ml-auto flex items-center gap-1.5 text-xs text-muted-foreground">
          Due within
          <select
            className="h-7 rounded-md border bg-background px-1.5 text-xs"
            value={horizon}
            onChange={(e) => setHorizon(Number(e.target.value))}
            aria-label="Due within how many days"
          >
            {[30, 45, 60, 90].map((d) => (
              <option key={d} value={d}>
                {d} days
              </option>
            ))}
          </select>
        </label>
      </div>
      {plants.length === 0 ? (
        <p className="text-[13px] text-muted-foreground">Nothing is due for reorder in the next {horizon} days.</p>
      ) : (
        <ul className="grid gap-2">
          {plants.map((p) => (
            <li key={`${p.customer_id}-${p.plant}`} className="grid gap-1 rounded-md border p-3 text-[13px]">
              <div className="flex flex-wrap items-center gap-2">
                <CompanyLink name={p.customer} className="font-medium" />
                <span className="text-xs text-muted-foreground">{p.plant}</span>
                <span className="text-xs text-muted-foreground">
                  {p.parts.length} part{p.parts.length === 1 ? '' : 's'}
                  {p.soonest_days != null
                    ? p.soonest_days < 0
                      ? `, the first is already past due by ${-p.soonest_days} days`
                      : `, the first in ${p.soonest_days} day${p.soonest_days === 1 ? '' : 's'}`
                    : ''}
                </span>
                <Button
                  size="xs"
                  variant="outline"
                  className="ml-auto"
                  onClick={() => {
                    setAsking(p);
                    setTo('');
                  }}
                >
                  Draft a reminder
                </Button>
              </div>
              <ul className="grid gap-0.5 text-xs text-muted-foreground">
                {p.parts.slice(0, 6).map((x, i) => (
                  <li key={i}>
                    {[x.equipment_tag, x.component, x.item].filter(Boolean).join(' · ') || 'A part'}
                    {x.days_remaining != null
                      ? x.days_remaining < 0
                        ? `: past due by about ${-x.days_remaining} days`
                        : `: about ${x.days_remaining} days left`
                      : ''}
                    {x.projected_date ? ` (around ${day(x.projected_date)})` : ''}
                    {x.wear_pct != null ? `, ${Math.round(x.wear_pct)}% worn` : ''}
                  </li>
                ))}
              </ul>
            </li>
          ))}
        </ul>
      )}
      {q.data.note && <p className="text-xs text-muted-foreground">{q.data.note}</p>}
      {asking && (
        <Dialog open onOpenChange={(o) => !o && setAsking(null)}>
          <DialogContent className="sm:max-w-md">
            <DialogHeader>
              <DialogTitle>Remind {asking.customer}</DialogTitle>
              <DialogDescription>
                A friendly note about the parts at {asking.plant} that will need replacing soon. You read it and send it from Email.
              </DialogDescription>
            </DialogHeader>
            <Field label="Who it goes to (their email)">
              <Input type="email" value={to} onChange={(e) => setTo(e.target.value)} />
            </Field>
            <DialogFooter>
              <Button variant="ghost" onClick={() => setAsking(null)}>
                <T>Cancel</T>
              </Button>
              <Button disabled={!to.trim() || make.isPending} onClick={() => make.mutate(asking)}>
                {make.isPending && <Loader2 className="animate-spin" />} Make the draft
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      )}
    </section>
  );
}

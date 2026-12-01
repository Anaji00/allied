'use client';

import { useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { Loader2, ShieldCheck } from 'lucide-react';
import { Field } from '@/components/data/filters';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import { useAuth } from '@/context/AuthContext';
import { authFetch } from '@/lib/api';

type Out = {
  masked_text: string;
  placeholders: Record<string, number>;
  placeholder_total: number;
  refused: string[];
  would_be_sent: boolean;
  note?: string;
};

/** Paste text and see what a hosted AI would be shown: names, amounts and numbers swapped for labels. Nothing is sent and no AI is called. */
export function MaskingPreview() {
  const { hasRole } = useAuth();
  const [text, setText] = useState('');
  const [job, setJob] = useState('');
  const run = useMutation({
    mutationFn: async () => {
      const res = await authFetch('/api/v1/ai/mask-preview', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text, ...(job.trim() ? { job: job.trim() } : {}) }),
      });
      const body = (await res.json().catch(() => null)) as (Out & { detail?: unknown }) | null;
      if (!res.ok) throw new Error(typeof body?.detail === 'string' ? body.detail : `That didn’t work (${res.status}).`);
      return body as Out;
    },
  });
  if (!hasRole('OPERATOR')) return null;
  const r = run.data;
  return (
    <section className="grid gap-3 rounded-lg border bg-card p-4" aria-label="What the AI would see">
      <div className="flex items-center gap-2">
        <ShieldCheck className="size-4 text-info" aria-hidden />
        <h2 className="text-sm font-semibold">What the AI would see</h2>
      </div>
      <p className="text-xs text-muted-foreground">
        Customer and vendor names, amounts, numbers, emails and phone numbers are hidden before any text goes to the AI. Paste something to
        see exactly what would go. Nothing is sent from here.
      </p>
      <Field label="The text">
        <Textarea rows={5} value={text} maxLength={20000} onChange={(e) => setText(e.target.value)} />
      </Field>
      <Field label="A job to hide as well (optional, for example JOB-2026-0001)">
        <Input className="max-w-xs" value={job} onChange={(e) => setJob(e.target.value)} />
      </Field>
      <div>
        <Button size="sm" disabled={!text.trim() || run.isPending} onClick={() => run.mutate()}>
          {run.isPending && <Loader2 className="animate-spin" />} Show what it would see
        </Button>
      </div>
      {run.error && <p className="text-xs text-bad">{(run.error as Error).message}</p>}
      {r && (
        <div className="grid gap-2 text-[13px]">
          <p className={r.would_be_sent ? 'text-ok' : 'font-medium text-warn'}>
            {r.would_be_sent
              ? `Safe to send: ${r.placeholder_total} thing${r.placeholder_total === 1 ? '' : 's'} hidden.`
              : 'This would NOT be sent, because something could not be hidden:'}
          </p>
          {r.refused.length > 0 && (
            <ul className="list-disc pl-5 text-warn">
              {r.refused.map((x, i) => (
                <li key={i}>{x}</li>
              ))}
            </ul>
          )}
          <pre className="rounded-md bg-muted/40 p-3 text-xs whitespace-pre-wrap">{r.masked_text}</pre>
          <p className="text-xs text-muted-foreground">
            {Object.entries(r.placeholders)
              .map(([k, v]) => `${v} ${k.toLowerCase()}`)
              .join(' · ')}
          </p>
          {r.note && <p className="text-xs text-muted-foreground">{r.note}</p>}
        </div>
      )}
    </section>
  );
}

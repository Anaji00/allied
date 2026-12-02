'use client';

import { ask } from '@/lib/ask';
import { useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { toast } from 'sonner';
import { Loader2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Textarea } from '@/components/ui/textarea';
import { useAuth } from '@/context/AuthContext';
import { authFetch } from '@/lib/api';

type Report = Record<string, unknown> & { errors?: unknown[]; warnings?: unknown[]; message?: string };

async function send(csv_text: string, commit: boolean): Promise<Report> {
  const res = await authFetch('/api/v1/landed-cost/tariffs/import', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ csv_text, commit }),
  });
  const out = (await res.json().catch(() => null)) as (Report & { detail?: unknown }) | null;
  if (!res.ok) throw new Error(typeof out?.detail === 'string' ? out.detail : `That didn’t work (${res.status}).`);
  return out ?? {};
}

const line = (x: unknown) => (typeof x === 'string' ? x : JSON.stringify(x));

/** For managers: paste duty rates as a table (CSV). It is checked first and shows what it found; loading is all or nothing, and a repeat adds nothing. */
export function TariffImport() {
  const { hasRole } = useAuth();
  const [csv, setCsv] = useState('');
  const [report, setReport] = useState<Report | null>(null);
  const check = useMutation({
    mutationFn: () => send(csv, false),
    onSuccess: setReport,
    onError: (e) => toast.error('It could not be checked', { description: e.message }),
  });
  const load = useMutation({
    mutationFn: () => send(csv, true),
    onSuccess: (r) => {
      setReport(r);
      toast.success('Duty rates loaded');
    },
    onError: (e) => toast.error('Nothing was loaded', { description: e.message }),
  });
  if (!hasRole('MANAGER')) return null;
  const errors = (report?.errors ?? []) as unknown[];
  const warnings = (report?.warnings ?? []) as unknown[];
  return (
    <section className="grid gap-2 rounded-lg border bg-card p-4" aria-label="Load duty rates from a table">
      <h2 className="text-sm font-semibold">Load duty rates from a table</h2>
      <p className="text-xs text-muted-foreground">
        Paste rows from a spreadsheet saved as CSV. Press Check first: it shows what it found and changes nothing. Loading is all or
        nothing, and loading the same rows again adds nothing. The country is a two-letter code or left blank.
      </p>
      <Textarea
        rows={5}
        value={csv}
        onChange={(e) => {
          setCsv(e.target.value);
          setReport(null);
        }}
        aria-label="Duty rates as CSV"
      />
      <div className="flex flex-wrap gap-2">
        <Button size="sm" variant="outline" disabled={!csv.trim() || check.isPending} onClick={() => check.mutate()}>
          {check.isPending && <Loader2 className="animate-spin" />} Check it
        </Button>
        <Button
          size="sm"
          disabled={!csv.trim() || !report || errors.length > 0 || load.isPending}
          title={!report ? 'Check it first' : errors.length ? 'Fix what the check found first' : undefined}
          onClick={() => {
            void ask('Load these duty rates now? Loading is all or nothing.').then((yes) => {
              if (yes) load.mutate();
            });
          }}
        >
          {load.isPending && <Loader2 className="animate-spin" />} Load them
        </Button>
      </div>
      {report && (
        <div className="grid gap-1 rounded-md bg-muted/40 p-3 text-[13px]">
          {report.message && <p className="font-medium">{report.message}</p>}
          {errors.length > 0 && (
            <ul className="grid gap-0.5 text-bad">
              {errors.slice(0, 10).map((e, i) => (
                <li key={i}>{line(e)}</li>
              ))}
            </ul>
          )}
          {warnings.length > 0 && (
            <ul className="grid gap-0.5 text-warn">
              {warnings.slice(0, 10).map((e, i) => (
                <li key={i}>{line(e)}</li>
              ))}
            </ul>
          )}
          {errors.length === 0 && !report.message && <p>The rows look fine. Press Load them to save them.</p>}
        </div>
      )}
    </section>
  );
}

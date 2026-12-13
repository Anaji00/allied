'use client';

import { useQueryClient } from '@tanstack/react-query';
import { Copy, Loader2 } from 'lucide-react';
import { useState } from 'react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { authFetch } from '@/lib/api';
import { ask } from '@/lib/ask';

type Row = { id: string; would?: string; name?: string; reason?: string };
type Out = {
  would_make?: number | { id: string; name?: string; customer?: string }[];
  skipped_reasons?: { id: string; name?: string; reason?: string }[];
  would_make_total?: number;
  skipped_reasons_total?: number;
  would_skip?: number;
  results?: Row[];
  confirm?: { path?: string; body?: Record<string, unknown> };
  preview?: boolean;
  created?: number;
  made?: number;
  updated?: number;
  skipped?: number;
  failed?: number;
  message?: string;
  detail?: unknown;
};

const post = async (path: string, body: Record<string, unknown>) => {
  const res = await authFetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }).catch(
    () => null,
  );
  const out = (await res?.json().catch(() => null)) as Out | null;
  return { ok: Boolean(res?.ok), out };
};

/** Preview first, say the numbers in plain words, ask, then confirm. Returns true when jobs were made. */
export async function makeJobsWithPreview(path: string, body: Record<string, unknown>, what: string): Promise<boolean> {
  const first = await post(path, body);
  if (!first.ok) {
    toast.error('The jobs weren’t made', { description: typeof first.out?.detail === 'string' ? first.out.detail : undefined });
    return false;
  }
  if (first.out?.preview) {
    const wm = first.out.would_make;
    const n = typeof wm === 'number' ? wm : (first.out.would_make_total ?? first.out.created ?? 0);
    const skipped = first.out.would_skip ?? first.out.skipped_reasons_total ?? first.out.skipped ?? 0;
    const reasons = [...new Set((first.out.results ?? []).filter((r) => r.would === 'skip' && r.reason).map((r) => r.reason))].slice(0, 3);
    if (n === 0) {
      toast.info(`Nothing to make: no ${what} need a job${skipped ? ` (${skipped} skipped)` : ''}.`);
      return false;
    }
    const line = `${n} job${n === 1 ? '' : 's'} would be created${skipped ? `, ${skipped} skipped${reasons.length ? ` (${reasons.join('; ')})` : ''}` : ''}. Nothing is sent to monday. Make them?`;
    if (
      !(await ask(line, {
        yes: `Yes, make ${n}`,
        details: [
          {
            heading: `Would make (${n})`,
            lines: (Array.isArray(wm) ? wm : []).map((w) => [w.name, w.customer].filter(Boolean).join(' · ') || w.id),
          },
          {
            heading: `Skipped (${skipped})`,
            lines: [
              ...(first.out.skipped_reasons ?? []).map((r) => `${r.name || r.id}: ${r.reason ?? ''}`),
              ...(first.out.results ?? []).filter((r) => r.would === 'skip').map((r) => `${r.name || r.id}: ${r.reason ?? ''}`),
            ],
          },
        ],
      }))
    )
      return false;
    const second = await post(path, first.out.confirm?.body ?? { ...body, confirm: true });
    if (!second.ok) {
      toast.error('The jobs weren’t made', { description: typeof second.out?.detail === 'string' ? second.out.detail : undefined });
      return false;
    }
    toast.success(second.out?.message ?? `Made ${second.out?.created ?? n} jobs`);
    return true;
  }
  toast.success(first.out?.message ?? `Made ${first.out?.made ?? first.out?.created ?? 0} jobs`);
  return true;
}

/** Manager-only: copy every monday item that is not a job yet into jobs. Shows the counts before anything is made. */
export function CopyAllButton() {
  const client = useQueryClient();
  const [busy, setBusy] = useState(false);
  return (
    <Button
      variant="ghost"
      size="sm"
      disabled={busy}
      onClick={async () => {
        setBusy(true);
        const made = await makeJobsWithPreview('/api/v1/board-edit/boards/sync-to-jobs', {}, 'monday items');
        setBusy(false);
        if (made) void client.invalidateQueries({ queryKey: ['boards'] });
      }}
    >
      {busy ? <Loader2 className="animate-spin" /> : <Copy />}
      Copy all monday items into jobs
    </Button>
  );
}

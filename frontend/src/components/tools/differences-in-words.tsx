'use client';

import { useMutation } from '@tanstack/react-query';
import { toast } from 'sonner';
import { Loader2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { authFetch } from '@/lib/api';

type Out = { headline: string; lines: string[] };

/** The drawing comparison said in plain sentences, under the picture and never in place of it. Every number comes from the comparison itself; no AI. */
export function DifferencesInWords({ result }: { result: Record<string, unknown> }) {
  const say = useMutation({
    mutationFn: async () => {
      const { overlay_png_base64: _drop, ...rest } = result as { overlay_png_base64?: unknown } & Record<string, unknown>;
      void _drop;
      const res = await authFetch('/api/v1/ai/drawing-differences', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ result: rest }),
      });
      const body = (await res.json().catch(() => null)) as (Out & { detail?: unknown }) | null;
      if (!res.ok) throw new Error(typeof body?.detail === 'string' ? body.detail : `That didn’t work (${res.status}).`);
      return body as Out;
    },
    onError: (e) => toast.error('It could not be said in words', { description: e.message }),
  });
  return (
    <div className="grid gap-2">
      {!say.data && (
        <Button size="sm" variant="outline" className="justify-self-start" disabled={say.isPending} onClick={() => say.mutate()}>
          {say.isPending && <Loader2 className="animate-spin" />} Say the differences in words
        </Button>
      )}
      {say.data && (
        <div className="grid gap-1 rounded-md border bg-muted/30 p-3 text-[13px]" aria-label="The differences in words">
          <p className="font-medium">{say.data.headline}</p>
          <ul className="grid gap-0.5 text-muted-foreground">
            {say.data.lines.map((l, i) => (
              <li key={i}>{l}</li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

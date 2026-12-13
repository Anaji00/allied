'use client';

import { useEffect, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { onAsk, type AskOptions } from '@/lib/ask';

/** The one place a yes-or-no question is shown, so every question looks the same and says plainly what the buttons do. */
export function AskHost() {
  const [q, setQ] = useState<{ message: string; options: AskOptions; resolve: (yes: boolean) => void } | null>(null);
  useEffect(() => {
    onAsk((p) => setQ(p));
    return () => onAsk(null);
  }, []);
  const answer = (yes: boolean) => {
    q?.resolve(yes);
    setQ(null);
  };
  return (
    <Dialog open={Boolean(q)} onOpenChange={(o) => !o && answer(false)}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>{q?.options.title ?? 'Are you sure?'}</DialogTitle>
          <DialogDescription className="whitespace-pre-line">{q?.message}</DialogDescription>
        </DialogHeader>
        {q?.options.details
          ?.filter((d) => d.lines.length > 0)
          .map((d) => (
            <details key={d.heading} className="rounded-md border px-3 py-2 text-sm">
              <summary className="cursor-pointer font-medium">{d.heading}</summary>
              <ul className="mt-2 grid max-h-48 gap-1 overflow-y-auto text-muted-foreground">
                {d.lines.map((l, i) => (
                  <li key={i}>{l}</li>
                ))}
              </ul>
            </details>
          ))}
        <DialogFooter>
          <Button variant="ghost" onClick={() => answer(false)}>
            {q?.options.no ?? 'No, go back'}
          </Button>
          <Button autoFocus onClick={() => answer(true)}>
            {q?.options.yes ?? 'Yes, continue'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

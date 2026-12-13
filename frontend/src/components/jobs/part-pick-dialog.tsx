'use client';

import { useState } from 'react';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';

type Line = {
  description?: string;
  quantity?: number | string;
  needs_part?: boolean;
  pick_refused?: boolean;
  part_candidates?: { name: string; description?: string; why?: string }[];
};

const NONE = '__none__';

/** Some lines match no part in the parts list. Pick the closest part for each; the pick lives on this sales order only and nothing is written to the parts list. */
export function PartPickDialog({ lines, onDone }: { lines: Line[]; onDone: (picks: Record<string, string> | null) => void }) {
  // Line numbers are 1-based, as the server counts them.
  const flagged = lines.map((l, i) => ({ l, n: String(i + 1) })).filter((x) => x.l.needs_part);
  const [picks, setPicks] = useState<Record<string, string>>({});
  const complete = flagged.every((x) => picks[x.n] && picks[x.n] !== NONE);
  const noneChosen = flagged.some((x) => picks[x.n] === NONE);
  return (
    <Dialog open onOpenChange={(o) => !o && onDone(null)}>
      <DialogContent className="max-h-[90svh] grid-cols-[minmax(0,1fr)] overflow-y-auto sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>Which part is it?</DialogTitle>
          <DialogDescription>
            {flagged.length === 1 ? 'One line does' : `${flagged.length} lines do`} not match a part in the parts list. Pick the closest
            one. The pick is kept on this order only.
          </DialogDescription>
        </DialogHeader>
        <div className="grid gap-4">
          {flagged.map(({ l, n }) => (
            <fieldset key={n} className="grid gap-1.5">
              <legend className="mb-1 text-sm font-medium">
                {l.description ?? `Line ${n}`}
                {l.quantity != null && <span className="font-normal text-muted-foreground">, {l.quantity} pieces</span>}
              </legend>
              {l.pick_refused && (
                <p role="alert" className="text-sm text-warn">
                  That is not one of the offered parts. Pick one of the parts listed for this line.
                </p>
              )}
              {(l.part_candidates ?? []).map((c) => (
                <label
                  key={c.name}
                  className="flex cursor-pointer items-start gap-2 rounded-md border px-3 py-2 text-[13px] hover:bg-muted"
                >
                  <input
                    type="radio"
                    name={`part-${n}`}
                    className="mt-1"
                    checked={picks[n] === c.name}
                    onChange={() => setPicks((p) => ({ ...p, [n]: c.name }))}
                  />
                  <span className="grid">
                    <span className="font-medium">{c.name}</span>
                    {c.description && <span className="text-muted-foreground">{c.description}</span>}
                    {c.why && <span className="text-xs text-muted-foreground">{c.why}</span>}
                  </span>
                </label>
              ))}
              <label className="flex cursor-pointer items-center gap-2 rounded-md border px-3 py-2 text-[13px] hover:bg-muted">
                <input
                  type="radio"
                  name={`part-${n}`}
                  checked={picks[n] === NONE}
                  onChange={() => setPicks((p) => ({ ...p, [n]: NONE }))}
                />
                None of these: ask for the part to be added
              </label>
            </fieldset>
          ))}
          {noneChosen && (
            <p role="status" className="text-sm text-muted-foreground">
              Nothing was written. Ask whoever keeps the parts list to add it, then try again.
            </p>
          )}
        </div>
        <DialogFooter>
          <Button variant="ghost" onClick={() => onDone(null)}>
            Not now
          </Button>
          <Button disabled={!complete} onClick={() => onDone(Object.fromEntries(Object.entries(picks)))}>
            Use these parts
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

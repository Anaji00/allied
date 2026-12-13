'use client';

import { useId, useState } from 'react';
import { CircleHelp } from 'lucide-react';

/** One plain sentence for each word staff may not know. Add new words here, not in the screens. */
export const GLOSSARY = {
  rfq: 'A request for quote: we ask a vendor what they would charge for a part.',
  redaction: 'Taking the customer’s name, prices and logos off a drawing before a vendor sees it.',
  blindShip: 'The vendor ships to the customer under our name, with no vendor papers or labels in the box.',
  bol: 'Bill of lading: the paper from the carrier that proves the goods were handed over to ship.',
  proforma: 'A bill sent before the work is done, so the customer can pay a deposit up front.',
  incoterm: 'Who pays for shipping and who carries the risk on the way, for example FOB.',
  tariffNumber: 'The code customs uses for what the goods are. It decides the duty.',
  namesToTidy: 'The same company or vendor typed in different ways. Pick one spelling so they count as one.',
} as const;

export type Term = keyof typeof GLOSSARY;

/** A small question mark that opens a one-line plain explanation beside the word. A tap works on a phone; there is no hover to rely on. */
export function Hint({ term, text, label }: { term?: Term; text?: string; label?: string }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const say = text ?? (term ? GLOSSARY[term] : '');
  if (!say) return null;
  return (
    <span className="inline-flex flex-wrap items-center gap-1 align-middle">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={id}
        aria-label={label ? `What is ${label}?` : 'What does this mean?'}
        className="inline-flex size-5 items-center justify-center rounded-full text-muted-foreground hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring/40"
        onClick={(e) => {
          e.stopPropagation();
          setOpen((o) => !o);
        }}
      >
        <CircleHelp className="size-3.5" />
      </button>
      {open && (
        <span id={id} role="note" className="rounded-md bg-muted/60 px-2 py-1 text-xs font-normal text-muted-foreground">
          {say}
        </span>
      )}
    </span>
  );
}

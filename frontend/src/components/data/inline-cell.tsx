'use client';

import { useRef, useState, type ReactNode } from 'react';
import { Check, Loader2, Lock, Pencil } from 'lucide-react';
import { authFetch } from '@/lib/api';
import { cn } from '@/lib/utils';

/** Save one field of a record by typed text. The server reads dates ("fri", "+3d"), people and choices as typed, and answers with a plain sentence when it refuses. */
export async function saveRecordField(kind: string, ref: string, field: string, text: string): Promise<void> {
  const res = await authFetch(`/api/v1/records/${encodeURIComponent(kind)}/${encodeURIComponent(ref)}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ field, text }),
  });
  if (!res.ok) {
    const body = (await res.json().catch(() => null)) as { detail?: unknown } | null;
    throw new Error(typeof body?.detail === 'string' ? body.detail : `That didn’t save (${res.status}).`);
  }
}

/**
 * A table cell you can change where it sits: click (or press Enter on it), type, Enter saves, Esc cancels, Enter also moves to the cell below.
 * It shows "Saving", then a tick, or the server's own sentence when it refused, and stays open so nothing typed is lost.
 * A cell the person cannot change shows a lock and says why when pointed at.
 */
export function InlineCell({
  value,
  shown,
  save,
  lockedReason,
  type = 'text',
  label,
  empty = '–',
}: {
  /** The raw value to edit. */
  value: string;
  /** How it reads when not being edited; defaults to the value. */
  shown?: ReactNode;
  /** Saves the typed text; throws a plain sentence to refuse. */
  save: (text: string) => Promise<unknown>;
  /** When set, the cell is locked and this is the reason. */
  lockedReason?: string;
  type?: 'text' | 'date' | 'email';
  label: string;
  empty?: ReactNode;
}) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(value);
  const [state, setState] = useState<'idle' | 'saving' | 'saved'>('idle');
  const [error, setError] = useState<string | null>(null);
  const cell = useRef<HTMLSpanElement>(null);
  const display = shown ?? (value ? value : empty);

  if (lockedReason)
    return (
      <span className="inline-flex items-center gap-1 text-muted-foreground" title={lockedReason}>
        {display}
        <Lock className="size-3 opacity-60" aria-label={lockedReason} />
      </span>
    );

  const below = () => {
    const td = cell.current?.closest('td');
    const tr = td?.closest('tr')?.nextElementSibling;
    const col = td ? Array.from(td.parentElement?.children ?? []).indexOf(td) : -1;
    (tr?.children[col]?.querySelector('[data-inline-open]') as HTMLElement | null)?.click();
  };
  const commit = async () => {
    if (state === 'saving') return;
    if (text.trim() === value.trim()) {
      setEditing(false);
      return;
    }
    setState('saving');
    setError(null);
    try {
      await save(text.trim());
      setState('saved');
      setEditing(false);
      setTimeout(() => setState('idle'), 1600);
      below();
    } catch (e) {
      setState('idle');
      setError(e instanceof Error ? e.message : 'That didn’t save.');
    }
  };

  if (editing)
    return (
      <span className="grid gap-0.5" ref={cell}>
        <input
          autoFocus
          type={type}
          aria-label={label}
          value={text}
          disabled={state === 'saving'}
          onChange={(e) => setText(e.target.value)}
          onClick={(e) => e.stopPropagation()}
          onKeyDown={(e) => {
            e.stopPropagation();
            if (e.key === 'Enter') {
              e.preventDefault();
              void commit();
            } else if (e.key === 'Escape') {
              setText(value);
              setError(null);
              setEditing(false);
            }
          }}
          onBlur={() => {
            if (!error && state !== 'saving') void commit();
          }}
          className="h-7 w-full min-w-24 rounded-md border bg-background px-2 text-[13px] outline-none focus:ring-2 focus:ring-ring/40"
        />
        {state === 'saving' && (
          <span className="flex items-center gap-1 text-[11px] text-muted-foreground">
            <Loader2 className="size-3 animate-spin" /> Saving
          </span>
        )}
        {error && (
          <span role="alert" className="text-[11px] text-bad">
            {error} Esc to cancel.
          </span>
        )}
      </span>
    );

  return (
    <span ref={cell} className="inline-flex items-center gap-1">
      <button
        type="button"
        data-inline-open
        aria-label={`Change ${label}`}
        title="Click to change"
        className={cn(
          'group inline-flex min-h-7 items-center gap-1 rounded px-1 text-left hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring/40',
          state === 'saved' && 'bg-ok-soft',
        )}
        onClick={(e) => {
          e.stopPropagation();
          setText(value);
          setError(null);
          setEditing(true);
        }}
      >
        {display}
        {state === 'saved' ? (
          <Check className="size-3 text-ok" aria-label="Saved" />
        ) : (
          <Pencil className="size-3 opacity-0 group-hover:opacity-60 group-focus-visible:opacity-60" aria-hidden />
        )}
      </button>
    </span>
  );
}

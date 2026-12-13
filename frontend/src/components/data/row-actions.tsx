'use client';

import { useState } from 'react';
import { useRouter } from 'next/navigation';
import { toast } from 'sonner';
import { Loader2, MoreHorizontal } from 'lucide-react';
import { authFetch } from '@/lib/api';
import { ask } from '@/lib/ask';
import { upgradeAction } from '@/lib/take-and-reply';
import { Button } from '@/components/ui/button';
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu';

export type RowAction = { label: string; onClick: () => void; busy?: boolean; disabled?: boolean; hint?: string };

/**
 * The end of a table row: the one thing most people do next as a button, and everything
 * else behind a "…" menu. Clicking either does not open the row's detail panel.
 */
export function RowActions({ main, more = [], rowLabel }: { main?: RowAction | null; more?: RowAction[]; rowLabel: string }) {
  if (!main && !more.length) return null;
  return (
    <div className="flex items-center justify-end gap-1" onClick={(e) => e.stopPropagation()} onKeyDown={(e) => e.stopPropagation()}>
      {main && (
        <Button
          size="xs"
          variant="outline"
          disabled={main.disabled || main.busy}
          title={main.hint}
          onClick={main.onClick}
          aria-label={`${main.label}: ${rowLabel}`}
        >
          {main.busy && <Loader2 className="animate-spin" />}
          {main.label}
        </Button>
      )}
      {more.length > 0 && (
        <DropdownMenu>
          <DropdownMenuTrigger
            className="grid size-6 place-items-center rounded-md outline-none hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring"
            aria-label={`More for ${rowLabel}`}
          >
            <MoreHorizontal className="size-4" />
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            {more.map((a) => (
              <DropdownMenuItem key={a.label} disabled={a.disabled || a.busy} onClick={a.onClick}>
                {a.label}
              </DropdownMenuItem>
            ))}
          </DropdownMenuContent>
        </DropdownMenu>
      )}
    </div>
  );
}

/** An action the server offers on a row: a plain label and the route that does it (it only stages, drafts or records; nothing here sends mail or moves money). */
export type ServerAction = { label: string; method: string; path: string; body?: unknown; why?: string | null };

/** The one thing to do next on a row, as the server words it. Empty method and path with a reason means this person may not do it. */
export type NextAction = {
  label: string;
  method?: string | null;
  path?: string | null;
  body?: unknown;
  why?: string | null;
  locked_reason?: string | null;
};

/**
 * A row's actions with its `next_action` first, so the first button on every row is the server's one answer to "what do I do now".
 * A row the server gives no `next_action` keeps its own list, so nothing changes until the server sends it.
 */
export function withNext(row: { actions?: ServerAction[] | null; next_action?: NextAction | null }): ServerAction[] {
  const n = row.next_action;
  const first = n?.method && n.path ? [{ label: n.label, method: n.method, path: n.path, body: n.body, why: n.why }] : [];
  const rest = (row.actions ?? []).filter((a) => !first.some((f) => f.label === a.label && f.path === a.path));
  return [...first, ...rest];
}

/**
 * Turns the actions the server lists on a row into buttons: each asks first, runs, says what happened and reloads the list.
 * Returns a function that makes the RowAction list for one row's actions.
 */
export function useServerRowActions(refresh: () => void) {
  const [busy, setBusy] = useState<string | null>(null);
  const router = useRouter();
  /** The screen that shows a record the server points at by its data address (for a GET action, which only reads). */
  const screenFor = (path: string) => {
    const m = /^\/api\/v1\/(jobs|rfqs|orders|shipments)\/([^/?]+)/.exec(path);
    return m && m[1] === 'jobs' ? `/jobs/${m[2]}` : null;
  };
  return (actions: ServerAction[] | null | undefined, rowKey: string, openRow?: () => void): RowAction[] =>
    (actions ?? [])
      .map((x) => upgradeAction(x))
      .map((a) => ({
        label: a.label,
        hint: a.why ?? undefined,
        busy: busy === `${rowKey}:${a.label}`,
        onClick: () => {
          // Looking at something is a link, and a change that needs typing opens the row's own panel; neither runs blind.
          if (a.method === 'GET') {
            const to = screenFor(a.path);
            if (to) router.push(to);
            else openRow?.();
            return;
          }
          if (a.method === 'PATCH' && !a.body) {
            openRow?.();
            return;
          }
          void ask(`${a.label}: ${rowKey}?`, { yes: `Yes, ${a.label.toLowerCase()}` }).then(async (yes) => {
            if (!yes) return;
            setBusy(`${rowKey}:${a.label}`);
            try {
              const res = await authFetch(a.path, {
                method: a.method,
                headers: a.body ? { 'Content-Type': 'application/json' } : undefined,
                body: a.body ? JSON.stringify(a.body) : undefined,
              });
              const out = (await res.json().catch(() => null)) as { detail?: unknown; message?: string } | null;
              if (!res.ok) throw new Error(typeof out?.detail === 'string' ? out.detail : `That didn’t work (${res.status}).`);
              const made = JSON.stringify(out ?? {}).match(/JOB-\d{4}-\d{3,}/)?.[0];
              const noAddress = (out as { needs_address?: boolean } | null)?.needs_address;
              (noAddress ? toast.warning : toast.success)(
                made ? `Job ${made} is ready` : out?.message && typeof out.message === 'string' ? out.message : 'Done',
                {
                  action: made ? { label: 'Open it', onClick: () => router.push(`/jobs/${made}`) } : undefined,
                },
              );
              refresh();
            } catch (e) {
              toast.error('That didn’t work', { description: e instanceof Error ? e.message : undefined });
            } finally {
              setBusy(null);
            }
          });
        },
      }));
}

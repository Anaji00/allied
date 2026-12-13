'use client';

import { ask } from '@/lib/ask';
import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import { Loader2 } from 'lucide-react';
import { FilterChips } from '@/components/data/filters';
import { EmptyState, ErrorState, RowsSkeleton } from '@/components/data/states';
import { ToneBadge, type Tone } from '@/components/data/tone-badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import { useAuth } from '@/context/AuthContext';
import { authFetch } from '@/lib/api';
import { dateTime, since, words } from '@/lib/format';

const BASE = '/api/v1/monday-push';

type Status = {
  connected: boolean;
  read_only: boolean;
  can_push: boolean;
  staged: number;
  failed: number;
  counts: Record<string, number>;
  detail: string;
};
type Change = {
  id: number;
  kind: string;
  summary: string;
  status: string;
  error?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
  source?: string;
  attempts?: number;
};
type Preview = {
  id: number;
  summary: string;
  board?: string;
  item?: string;
  notes?: string[];
  changes?: { column: string; column_id?: string; now: unknown; becomes: unknown }[];
  comment?: string;
  new_row?: { name?: string; fields?: Record<string, unknown> };
};

const STATES = ['STAGED', 'CONFLICT', 'PUSHING', 'FAILED', 'PUSHED', 'SKIPPED', 'EXPIRED'] as const;
type State = (typeof STATES)[number];
const LABEL: Record<State, { label: string; tone: Tone }> = {
  STAGED: { label: 'Waiting to send', tone: 'info' },
  CONFLICT: { label: 'Changed on monday', tone: 'warn' },
  PUSHING: { label: 'Sending now', tone: 'info' },
  FAILED: { label: 'Didn’t send', tone: 'bad' },
  PUSHED: { label: 'Sent', tone: 'ok' },
  SKIPPED: { label: 'Skipped', tone: 'neutral' },
  EXPIRED: { label: 'Too old', tone: 'neutral' },
};
const KIND: Record<string, string> = {
  update_columns: 'Change a row',
  post_update: 'Add a comment',
  create_item: 'Add a row',
  move_item: 'Move a row',
  archive_item: 'Archive a row',
  duplicate_item: 'Copy a row',
  create_column: 'Add a column',
  rename_column: 'Rename a column',
  delete_column: 'Remove a column',
  create_group: 'Add a group',
  rename_group: 'Rename a group',
};
const show = (v: unknown) => (v === null || v === undefined || v === '' ? '–' : typeof v === 'object' ? JSON.stringify(v) : String(v));

async function call<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
  const res = await authFetch(`${BASE}${path}`, {
    method,
    cache: 'no-store',
    headers: body ? { 'Content-Type': 'application/json' } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!res.ok) {
    const detail = await res
      .json()
      .then((j) => j?.detail)
      .catch(() => null);
    const err = new Error(typeof detail === 'string' ? detail : `That didn’t work (${res.status}).`) as Error & { status?: number };
    err.status = res.status;
    throw err;
  }
  return (await res.json()) as T;
}

/** The count on the tab: how many changes are waiting to go to monday. */
export function useMondayStatus() {
  return useQuery({
    queryKey: ['monday-push', 'status'],
    queryFn: async (): Promise<Status | null> => {
      try {
        return await call<Status>('/status');
      } catch {
        return null;
      }
    },
    refetchInterval: 60_000,
    retry: false,
  });
}

/**
 * What the app would like to change on monday, listed like staged edits: look, skip what you don't want,
 * and a manager sends the rest. There is no switch here for monday's read-only setting; while it is on, nothing is sent.
 */
export function MondayChanges() {
  const { hasRole } = useAuth();
  const client = useQueryClient();
  const [state, setState] = useState<State>('STAGED');
  const [picked, setPicked] = useState<Set<number>>(() => new Set());
  const [editing, setEditing] = useState<{ id: number; kind: string; cols: Record<string, string>; text: string } | null>(null);
  const status = useMondayStatus();
  const list = useQuery({
    queryKey: ['monday-push', 'changes', state],
    queryFn: () => call<Change[]>(`/changes?state=${state}`),
    enabled: Boolean(status.data),
    retry: false,
  });
  const waiting = state === 'STAGED' || state === 'FAILED' || state === 'CONFLICT';
  const preview = useQuery({
    queryKey: ['monday-push', 'preview'],
    queryFn: async (): Promise<Preview[]> => {
      try {
        return await call<Preview[]>('/preview');
      } catch {
        return [];
      }
    },
    enabled: Boolean(status.data) && waiting && hasRole('OPERATOR'),
    retry: false,
  });
  const detail = new Map((preview.data ?? []).map((p) => [p.id, p]));
  const refresh = () => void client.invalidateQueries({ queryKey: ['monday-push'] });

  const act = useMutation({
    mutationFn: ({ path, method = 'POST', body }: { path: string; method?: string; body?: unknown }) =>
      call<{ message?: string; ok?: boolean }>(path, method, body),
    onSuccess: (r) => {
      if (r?.message) (r.ok === false ? toast.warning : toast.success)(r.message);
      setPicked(new Set());
      setEditing(null);
      refresh();
    },
    onError: (e) => toast.error('That didn’t go through', { description: e.message }),
  });

  if (status.isPending) return <RowsSkeleton rows={3} />;
  if (!status.data)
    return <EmptyState title="Not ready yet">The list of changes waiting for monday shows up here once it is turned on. Ask whoever looks after the app.</EmptyState>;
  const s = status.data;
  const rows = list.data ?? [];
  const chosenIds = rows.filter((r) => r.status === 'STAGED' && picked.has(r.id)).map((r) => r.id);
  const togglePick = (id: number) =>
    setPicked((cur) => {
      const next = new Set(cur);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  return (
    <div className="grid gap-4">
      <div className="grid gap-1.5 rounded-lg border bg-card p-4">
        <div className="flex flex-wrap items-center gap-2">
          <p className="text-sm font-medium">
            {s.staged} {s.staged === 1 ? 'change is' : 'changes are'} waiting
            {s.failed > 0 && `, ${s.failed} failed`}
          </p>
          <ToneBadge tone={s.can_push ? 'warn' : 'neutral'}>{s.can_push ? 'Sending is on' : 'Nothing is sent'}</ToneBadge>
          {hasRole('MANAGER') && !s.can_push && <span className="ml-auto text-xs text-muted-foreground">Sending is switched off.</span>}
          {hasRole('MANAGER') && s.can_push && s.staged === 0 && (
            <span className="ml-auto text-xs text-muted-foreground">Nothing is waiting.</span>
          )}
          {hasRole('MANAGER') && (
            <Button
              size="sm"
              className="ml-auto"
              disabled={!s.can_push || s.staged === 0 || act.isPending}
              onClick={async () => {
                const count = chosenIds.length || s.staged;
                const label = chosenIds.length
                  ? `${count} selected change${count === 1 ? '' : 's'}`
                  : `${count} change${count === 1 ? '' : 's'}`;
                if (await ask(`Send ${label} to monday? This changes the real board.`))
                  act.mutate({ path: '/push', body: chosenIds.length ? { ids: chosenIds } : {} });
              }}
            >
              {act.isPending && <Loader2 className="animate-spin" />}
              {chosenIds.length ? `Send ${chosenIds.length} selected to monday` : 'Send all to monday'}
            </Button>
          )}
        </div>
        <p className="text-xs text-muted-foreground">
          Edits and moves you make on the Boards screen wait here first — nothing changes on monday.com until a manager checks them and
          clicks Send. You can edit any waiting change, skip ones you don’t want, or tick boxes to send just a few.
        </p>
        <p className="text-xs text-muted-foreground">{s.detail}</p>
      </div>

      <FilterChips
        label="Show"
        value={state}
        onChange={setState}
        options={STATES.map((st) => ({
          value: st,
          label: LABEL[st].label,
          count: s.counts?.[st] ?? 0,
          tone: st === 'FAILED' ? ('bad' as const) : undefined,
        }))}
      />

      {list.isPending ? (
        <RowsSkeleton rows={3} />
      ) : list.isError ? (
        <ErrorState error={list.error} onRetry={() => void list.refetch()} />
      ) : rows.length === 0 ? (
        <EmptyState title={state === 'STAGED' ? 'All caught up' : 'Nothing here'}>
          {state === 'STAGED'
            ? 'When you edit or move rows on the Boards screen, your changes will wait here for review before going to monday.'
            : state === 'CONFLICT'
              ? 'No changes clashed with edits made directly on monday.'
              : 'No changes in this list.'}
        </EmptyState>
      ) : (
        <div className="grid gap-2">
          {state === 'STAGED' && hasRole('MANAGER') && rows.length > 1 && (
            <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
              <span>Tick boxes to send only certain changes, or leave unticked to send all.</span>
              <Button
                size="xs"
                variant="ghost"
                onClick={() => setPicked(chosenIds.length === rows.length ? new Set() : new Set(rows.map((r) => r.id)))}
              >
                {chosenIds.length === rows.length ? 'Clear selection' : 'Select all'}
              </Button>
            </div>
          )}
          <ul className="grid gap-3">
            {rows.map((c) => {
              const d = detail.get(c.id);
              const st = LABEL[c.status as State] ?? { label: words(c.status), tone: 'neutral' as Tone };
              return (
                <li key={c.id} className="grid gap-2 rounded-lg border bg-card p-4 text-[13px]">
                  <div className="flex flex-wrap items-center gap-2">
                    {c.status === 'STAGED' && hasRole('MANAGER') && (
                      <input
                        type="checkbox"
                        aria-label={`Select change ${c.id}`}
                        checked={picked.has(c.id)}
                        onChange={() => togglePick(c.id)}
                        className="size-4 accent-foreground"
                      />
                    )}
                    <span className="font-medium">{c.summary}</span>
                    <ToneBadge tone={st.tone}>{st.label}</ToneBadge>
                    <span className="text-xs text-muted-foreground">
                      {KIND[c.kind] ?? c.kind}
                      {d?.board ? ` · ${d.board}` : ''}
                      {d?.item ? ` · ${d.item}` : ''}
                      {c.created_at ? ` · ${since(c.created_at)}` : ''}
                    </span>
                    <span className="ml-auto flex gap-1.5">
                      {c.status === 'STAGED' &&
                        hasRole('OPERATOR') &&
                        (c.kind === 'update_columns' || c.kind === 'post_update') &&
                        editing?.id !== c.id && (
                          <Button
                            size="xs"
                            variant="outline"
                            disabled={act.isPending}
                            onClick={() =>
                              setEditing({
                                id: c.id,
                                kind: c.kind,
                                cols: Object.fromEntries(
                                  (d?.changes ?? []).map((x) => [x.column_id ?? x.column, show(x.becomes) === '–' ? '' : show(x.becomes)]),
                                ),
                                text: d?.comment ?? '',
                              })
                            }
                          >
                            Edit
                          </Button>
                        )}
                      {c.status === 'STAGED' && hasRole('OPERATOR') && (
                        <Button
                          size="xs"
                          variant="ghost"
                          disabled={act.isPending}
                          onClick={() => act.mutate({ path: `/changes/${c.id}/skip` })}
                        >
                          Skip
                        </Button>
                      )}
                      {c.status === 'SKIPPED' && hasRole('OPERATOR') && (
                        <Button
                          size="xs"
                          variant="outline"
                          disabled={act.isPending}
                          onClick={() => act.mutate({ path: `/changes/${c.id}/unskip` })}
                        >
                          Put back
                        </Button>
                      )}
                      {c.status === 'CONFLICT' && hasRole('MANAGER') && (
                        <Button
                          size="xs"
                          variant="outline"
                          disabled={act.isPending}
                          onClick={() => act.mutate({ path: `/changes/${c.id}/rebase` })}
                        >
                          Keep my edit
                        </Button>
                      )}
                      {c.status === 'FAILED' && hasRole('MANAGER') && (
                        <Button
                          size="xs"
                          variant="outline"
                          disabled={act.isPending}
                          onClick={() => act.mutate({ path: `/changes/${c.id}/retry` })}
                        >
                          Try again
                        </Button>
                      )}
                    </span>
                  </div>
                  {editing?.id === c.id && (
                    <div className="grid gap-2 rounded-md border bg-muted/30 p-3">
                      {editing.kind === 'update_columns' ? (
                        Object.entries(editing.cols).map(([k, v]) => (
                          <label key={k} className="grid gap-1 text-xs">
                            <span className="font-medium text-muted-foreground">
                              {d?.changes?.find((x) => (x.column_id ?? x.column) === k)?.column ?? k}
                            </span>
                            <Input value={v} onChange={(e) => setEditing({ ...editing, cols: { ...editing.cols, [k]: e.target.value } })} />
                          </label>
                        ))
                      ) : (
                        <Textarea
                          rows={3}
                          value={editing.text}
                          onChange={(e) => setEditing({ ...editing, text: e.target.value })}
                          aria-label="Comment text"
                        />
                      )}
                      <div className="flex justify-end gap-2">
                        <Button size="xs" variant="ghost" onClick={() => setEditing(null)}>
                          Cancel
                        </Button>
                        <Button
                          size="xs"
                          disabled={act.isPending}
                          onClick={() =>
                            act.mutate({
                              path: `/changes/${c.id}`,
                              method: 'PATCH',
                              body: {
                                ...(editing.kind === 'update_columns' ? { columns: editing.cols } : { text: editing.text }),
                                version: c.updated_at ?? undefined,
                              },
                            })
                          }
                        >
                          Save edit
                        </Button>
                      </div>
                    </div>
                  )}
                  {c.error && <p className="rounded-md bg-bad-soft p-2 text-xs text-bad">{c.error}</p>}
                  {d?.changes && d.changes.length > 0 && (
                    <table className="w-full text-xs">
                      <thead className="text-left text-muted-foreground">
                        <tr>
                          <th className="py-1 pr-3 font-medium">Column</th>
                          <th className="py-1 pr-3 font-medium">monday shows</th>
                          <th className="py-1 font-medium">It would become</th>
                        </tr>
                      </thead>
                      <tbody>
                        {d.changes.map((x, i) => (
                          <tr key={i} className="border-t">
                            <td className="py-1 pr-3 font-medium">{x.column}</td>
                            <td className="py-1 pr-3 text-muted-foreground">{show(x.now)}</td>
                            <td className="py-1">{show(x.becomes)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}
                  {d?.comment && <p className="rounded-md bg-muted/50 p-2 text-xs whitespace-pre-wrap">{d.comment}</p>}
                  {d?.new_row && (
                    <div className="grid gap-0.5 rounded-md bg-muted/50 p-2 text-xs">
                      <span className="font-medium">{d.new_row.name || 'New row'}</span>
                      {Object.entries(d.new_row.fields ?? {}).map(([k, v]) => (
                        <span key={k}>
                          <span className="text-muted-foreground">{k}: </span>
                          {show(v)}
                        </span>
                      ))}
                    </div>
                  )}
                  {d?.notes && d.notes.length > 0 && (
                    <ul className="grid gap-0.5 text-xs text-muted-foreground">
                      {d.notes.map((n, i) => (
                        <li key={i}>{n}</li>
                      ))}
                    </ul>
                  )}
                  {!waiting && c.created_at && <p className="text-xs text-muted-foreground">Waiting since {dateTime(c.created_at)}</p>}
                </li>
              );
            })}
          </ul>
        </div>
      )}
    </div>
  );
}

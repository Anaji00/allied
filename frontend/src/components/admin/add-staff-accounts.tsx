'use client';

import { useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import { Loader2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Textarea } from '@/components/ui/textarea';
import { useAuth } from '@/context/AuthContext';
import { authFetch } from '@/lib/api';

type Line = { line: number; name: string; email: string; role: string; why?: string };
type Out = {
  committed: boolean;
  new: Line[];
  created: Line[];
  refused: Line[];
  warnings: string[];
  admins_after?: number;
  passwords_set?: boolean;
  message?: string;
};

const ROLE: Record<string, string> = { VIEWER: 'Can look', OPERATOR: 'Can work', MANAGER: 'Manager', ADMIN: 'Administrator' };

async function send(text: string, commit: boolean): Promise<Out> {
  const res = await authFetch('/api/v1/auth/users/import', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ text, commit }),
  });
  const out = (await res.json().catch(() => null)) as (Out & { detail?: unknown }) | null;
  if (!res.ok) throw new Error(typeof out?.detail === 'string' ? out.detail : `That didn’t work (${res.status}).`);
  return out as Out;
}

/** Paste a list of staff (name, email, role), see who would be added and what is wrong, then confirm. Nobody can sign in until an administrator sets a first password. */
export function AddStaffAccounts() {
  const { hasRole } = useAuth();
  const client = useQueryClient();
  const [open, setOpen] = useState(false);
  const [text, setText] = useState('');
  const [preview, setPreview] = useState<Out | null>(null);
  const [created, setCreated] = useState<Out | null>(null);
  const check = useMutation({
    mutationFn: () => send(text, false),
    onSuccess: setPreview,
    onError: (e) => toast.error('Could not read the list', { description: e.message }),
  });
  const commit = useMutation({
    mutationFn: () => send(text, true),
    onSuccess: (r) => {
      setCreated(r);
      setPreview(null);
      void client.invalidateQueries({ queryKey: ['users'] });
    },
    onError: (e) => toast.error('Nothing was added', { description: e.message }),
  });
  if (!hasRole('MANAGER')) return null;
  const close = () => {
    setOpen(false);
    setText('');
    setPreview(null);
    setCreated(null);
  };
  if (!open)
    return (
      <Button size="sm" variant="outline" onClick={() => setOpen(true)}>
        Add staff accounts from a list
      </Button>
    );
  return (
    <section className="grid gap-2 rounded-lg border bg-card p-4" aria-label="Add staff accounts">
      <h3 className="text-sm font-semibold">Add staff accounts from a list</h3>
      {created ? (
        <div className="grid gap-2 text-[13px]">
          <p className="text-ok">
            {created.created.length} {created.created.length === 1 ? 'account was' : 'accounts were'} made.
          </p>
          <p className="rounded-md bg-warn-soft px-3 py-2 text-xs text-warn">
            Nobody can sign in yet. An administrator has to set a first password for each new person (open them in the list and set one).
            Nothing was sent to them.
          </p>
          <ul className="text-xs text-muted-foreground">
            {created.created.map((l) => (
              <li key={l.email}>
                {l.name} · {l.email} · {ROLE[l.role] ?? l.role}
              </li>
            ))}
          </ul>
          <div>
            <Button size="sm" variant="ghost" onClick={close}>
              Close
            </Button>
          </div>
        </div>
      ) : (
        <>
          <p className="text-xs text-muted-foreground">
            One person per line: name, email, and a role (viewer, operator, manager or administrator). You see who would be added before
            anything is made. Managers can add viewers and operators; managers and administrators need an administrator.
          </p>
          <Textarea
            rows={5}
            value={text}
            placeholder={'Dana Buyer, dana@example.com, operator\nSam Lee, sam@example.com, viewer'}
            onChange={(e) => {
              setText(e.target.value);
              setPreview(null);
            }}
          />
          {preview && (
            <div className="grid gap-2 text-[13px]">
              <p className="font-medium">
                {preview.new.length} {preview.new.length === 1 ? 'person' : 'people'} would be added.
              </p>
              {preview.new.length > 0 && (
                <ul className="text-xs">
                  {preview.new.map((l) => (
                    <li key={l.email}>
                      {l.name} · {l.email} · {ROLE[l.role] ?? l.role}
                    </li>
                  ))}
                </ul>
              )}
              {preview.refused.map((l) => (
                <p key={`${l.line}-${l.email}`} className="text-xs text-warn">
                  Line {l.line}: {l.name || l.email} — {l.why}
                </p>
              ))}
              {preview.warnings.map((w) => (
                <p key={w} className="rounded-md bg-warn-soft px-3 py-2 text-xs text-warn">
                  {w}
                </p>
              ))}
            </div>
          )}
          <div className="flex flex-wrap gap-2">
            {!preview || preview.new.length === 0 ? (
              <Button size="sm" disabled={!text.trim() || check.isPending} onClick={() => check.mutate()}>
                {check.isPending && <Loader2 className="animate-spin" />} Check the list
              </Button>
            ) : (
              <Button size="sm" disabled={commit.isPending} onClick={() => commit.mutate()}>
                {commit.isPending && <Loader2 className="animate-spin" />} Add {preview.new.length}{' '}
                {preview.new.length === 1 ? 'person' : 'people'}
              </Button>
            )}
            <Button size="sm" variant="ghost" onClick={close}>
              Cancel
            </Button>
          </div>
        </>
      )}
    </section>
  );
}

'use client';

import { useState, type FormEvent } from 'react';
import { Loader2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Field } from '@/components/data/filters';
import { useAuth } from '@/context/AuthContext';
import { authFetch } from '@/lib/api';
import { BrandMark } from './brand-mark';

/** Shown instead of the app when a new or reset account has not chosen its own password yet. Nothing else works until it is done. */
export function ChoosePassword({ onDone }: { onDone: () => void }) {
  const { replaceTokens, logoutEmployee, employeeName } = useAuth();
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [again, setAgain] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const mismatch = again.length > 0 && next !== again;

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (next !== again) return setError('The two new passwords are not the same.');
    setError('');
    setBusy(true);
    try {
      const res = await authFetch('/api/v1/auth/change-password', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ current_password: current, new_password: next }),
      });
      const body = (await res.json().catch(() => null)) as { detail?: unknown; access_token?: string; refresh_token?: string } | null;
      if (!res.ok) throw new Error(typeof body?.detail === 'string' ? body.detail : `That did not save (${res.status}).`);
      if (body?.access_token && body?.refresh_token) replaceTokens(body.access_token, body.refresh_token);
      onDone();
      // Start clean so every screen reads again with the new sign-in.
      window.location.reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'That did not save.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="grid min-h-svh place-items-center bg-background px-4 py-10">
      <form onSubmit={submit} className="grid w-full max-w-sm gap-5">
        <div className="grid justify-items-center gap-3 text-center">
          <BrandMark className="size-10" />
          <h1 className="text-xl font-semibold tracking-tight text-balance">Choose your own password</h1>
          <p className="text-sm text-muted-foreground">
            {employeeName ? `Welcome, ${employeeName}. ` : 'Welcome. '}
            Your account was set up with a temporary password. Pick one only you know, then you can start.
          </p>
        </div>
        <Field label="The temporary password you were given">
          <Input type="password" autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} required />
        </Field>
        <Field label="Your new password">
          <Input
            type="password"
            autoComplete="new-password"
            minLength={8}
            value={next}
            onChange={(e) => setNext(e.target.value)}
            required
          />
        </Field>
        <Field label="Type the new password again">
          <Input type="password" autoComplete="new-password" value={again} onChange={(e) => setAgain(e.target.value)} required />
        </Field>
        {(error || mismatch) && (
          <p role="alert" className="text-sm text-bad">
            {error || 'The two new passwords are not the same.'}
          </p>
        )}
        <Button type="submit" disabled={busy || !current || !next || next !== again}>
          {busy && <Loader2 className="animate-spin" />} Save and start
        </Button>
        <button type="button" onClick={logoutEmployee} className="text-xs text-muted-foreground underline underline-offset-2">
          Sign out
        </button>
      </form>
    </main>
  );
}

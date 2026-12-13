'use client';

import { useState, type FormEvent } from 'react';
import { Loader2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { T } from '@/components/t';
import { useAuth } from '@/context/AuthContext';
import { FALLBACK, setDeviceLanguage, translate, useLanguage } from '@/lib/language';
import { BrandMark } from './brand-mark';

/**
 * Every route is staff-only. The backend checks the password and issues the
 * token every later call carries; nothing here grants access by itself.
 */
export function SignIn() {
  const { loginEmployee } = useAuth();
  const { language } = useLanguage();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  // Why they were signed out (for example the password was changed on another device), kept until they sign in.
  const [error, setError] = useState(() => {
    if (typeof window === 'undefined') return '';
    try {
      return sessionStorage.getItem('allied.signin.notice') ?? '';
    } catch {
      return '';
    }
  });
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setError('');
    setBusy(true);
    try {
      const result = await loginEmployee(email.trim(), password);
      if (!result.ok) setError(result.error || 'Sign-in failed. Check your email and password.');
      else {
        try {
          sessionStorage.removeItem('allied.signin.notice');
        } catch {
          // Nothing to clear.
        }
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="grid min-h-svh place-items-center bg-background px-4 py-10">
      <div className="grid w-full max-w-sm gap-6">
        <div className="grid justify-items-center gap-3 text-center">
          <BrandMark className="size-10" />
          <div className="grid gap-1">
            <h1 className="text-xl font-semibold tracking-tight text-balance">
              <T>Sign in to Allied Operations</T>
            </h1>
            <p className="text-sm text-muted-foreground">
              <T>Use your work email and password.</T>
            </p>
          </div>
        </div>

        <div role="group" aria-label="Language" className="flex items-center justify-center gap-1">
          <span className="text-xs text-muted-foreground">
            <T>Language</T>:
          </span>
          {FALLBACK.map((o) => (
            <Button
              key={o.code}
              type="button"
              size="sm"
              variant={language === o.code ? 'default' : 'outline'}
              aria-pressed={language === o.code}
              onClick={() => setDeviceLanguage(o.code, true)}
            >
              {o.label}
            </Button>
          ))}
        </div>
        <form onSubmit={submit} className="grid gap-4 rounded-xl border bg-card p-6 shadow-sm">
          <div className="grid gap-1.5">
            <label htmlFor="allied-email" className="text-sm font-medium">
              <T>Work email</T>
            </label>
            <Input
              id="allied-email"
              type="email"
              autoComplete="username"
              placeholder="you@alliedweldingsystems.com"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              required
            />
          </div>
          <div className="grid gap-1.5">
            <label htmlFor="allied-password" className="text-sm font-medium">
              <T>Password</T>
            </label>
            <Input
              id="allied-password"
              type="password"
              autoComplete="current-password"
              maxLength={128}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              required
            />
          </div>
          {error && (
            <p role="alert" className="rounded-md bg-bad-soft px-3 py-2 text-sm text-bad">
              {translate(error, language)}
            </p>
          )}
          <Button type="submit" disabled={busy} className="w-full">
            {busy && <Loader2 className="animate-spin" />}
            {busy ? <T>Signing in…</T> : <T>Sign in</T>}
          </Button>
        </form>
      </div>
    </main>
  );
}

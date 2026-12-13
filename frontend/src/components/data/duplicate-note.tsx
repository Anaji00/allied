'use client';

import { useEffect, useState } from 'react';
import Link from 'next/link';
import { useQuery } from '@tanstack/react-query';
import { authFetch } from '@/lib/api';

type Candidate = { id: string; label: string; why: string; score: number; link?: string | null };
type Answer = { count: number; candidates: Candidate[]; message?: string };

/**
 * "Looks like X: use it?" under an add form. Reads only; it never merges or changes anything.
 * Pass what the person has typed so far; it waits for them to pause, then asks once.
 */
export function DuplicateNote({
  kind,
  fields,
  onUse,
}: {
  kind: 'customer' | 'vendor' | 'contact' | 'lead' | 'rfq' | 'po';
  fields: Record<string, string | undefined>;
  /** Called when the person chooses an existing record instead of making a new one. Without it, the match is a link. */
  onUse?: (c: Candidate) => void;
}) {
  const clean = Object.fromEntries(Object.entries(fields).filter(([, v]) => v && v.trim().length >= 3));
  const key = JSON.stringify(clean);
  const [settled, setSettled] = useState('');
  useEffect(() => {
    const t = setTimeout(() => setSettled(key), 600);
    return () => clearTimeout(t);
  }, [key]);
  const live = settled === key && key !== '{}';
  const q = useQuery({
    queryKey: ['duplicates', kind, settled],
    enabled: live,
    retry: false,
    staleTime: 30_000,
    queryFn: async (): Promise<Answer | null> => {
      const res = await authFetch('/api/v1/duplicates/check', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ kind, ...JSON.parse(settled) }),
      }).catch(() => null);
      return res?.ok ? ((await res.json()) as Answer) : null;
    },
  });
  const found = live ? (q.data?.candidates ?? []) : [];
  if (!found.length) return null;
  return (
    <div role="status" className="grid gap-1 rounded-md bg-warn-soft px-3 py-2 text-xs text-warn">
      <span className="font-medium">{q.data?.message ?? 'This looks like something already on file.'}</span>
      <ul className="grid gap-0.5">
        {found.map((c) => (
          <li key={c.id} className="flex flex-wrap items-center gap-x-2">
            <span>
              {c.label} <span className="opacity-80">({c.why})</span>
            </span>
            {c.link && (
              <Link href={c.link} className="underline underline-offset-2">
                Open it
              </Link>
            )}
            {onUse && (
              <button type="button" className="underline underline-offset-2" onClick={() => onUse(c)}>
                Use it
              </button>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}

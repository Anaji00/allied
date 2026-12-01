'use client';

import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Sparkles } from 'lucide-react';
import { useAuth } from '@/context/AuthContext';
import { authFetch } from '@/lib/api';
import { dateTime } from '@/lib/format';
import type { Job } from './job-types';

type Point = {
  text: string;
  source?: number;
  check_this?: boolean;
  from?: { author?: string; at?: string; text?: string } | null;
};
type Out = {
  messages: number;
  source: 'ai' | 'rules' | 'none';
  engineer_needs: Point[];
  blocked: Point[];
  management_decides: Point[];
  note?: string;
};

function Group({ title, points }: { title: string; points: Point[] }) {
  const [open, setOpen] = useState<number | null>(null);
  if (points.length === 0) return null;
  return (
    <div className="grid gap-1">
      <p className="text-xs font-medium text-muted-foreground">{title}</p>
      <ul className="grid gap-1.5">
        {points.map((p, i) => (
          <li key={i} className="grid gap-1 text-[13px]">
            <span>
              {p.text}
              {p.check_this && <span className="ml-2 rounded-full bg-warn-soft px-1.5 py-0.5 text-[11px] text-warn">Check this one</span>}
              {p.from && (
                <button
                  type="button"
                  className="ml-2 text-xs text-muted-foreground underline underline-offset-2"
                  aria-expanded={open === i}
                  onClick={() => setOpen(open === i ? null : i)}
                >
                  {open === i ? 'Hide the original' : 'Show the original'}
                </button>
              )}
            </span>
            {open === i && p.from && (
              <blockquote className="border-l-2 pl-3 text-xs whitespace-pre-line text-muted-foreground">
                {p.from.author ? `${p.from.author}${p.from.at ? `, ${dateTime(p.from.at)}` : ''}: ` : ''}
                {p.from.text}
              </blockquote>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}

/** The comments on a job, sorted into what engineering needs, what is blocked and what management decides. A reading aid with the original one tap away. */
export function ThreadSummary({ job }: { job: Job }) {
  const { hasRole } = useAuth();
  const q = useQuery({
    queryKey: ['thread-summary', job.ref],
    enabled: hasRole('OPERATOR'),
    retry: false,
    queryFn: async () => {
      const res = await authFetch(`/api/v1/ai/thread-summary?item_type=job&item_ref=${encodeURIComponent(job.ref)}`, {
        cache: 'no-store',
      }).catch(() => null);
      return res?.ok ? ((await res.json().catch(() => null)) as Out | null) : null;
    },
  });
  // No route, nothing to read, or no comments yet: the panel stays out of the way.
  if (!hasRole('OPERATOR') || !q.data || q.data.source === 'none') return null;
  const d = q.data;
  return (
    <section className="grid gap-2 rounded-lg border border-info/40 bg-info-soft/30 p-4" aria-label="The discussion in short">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="text-sm font-semibold">The discussion in short</h2>
        <span className="inline-flex items-center gap-1 rounded-full bg-info-soft px-2 py-0.5 text-xs font-medium text-info">
          <Sparkles className="size-3" aria-hidden /> {d.source === 'ai' ? 'AI suggestion, check it' : 'Sorted by plain rules, check it'}
        </span>
        <span className="text-xs text-muted-foreground">
          from {d.messages} comment{d.messages === 1 ? '' : 's'}
        </span>
      </div>
      <Group title="Engineering needs" points={d.engineer_needs} />
      <Group title="Blocked" points={d.blocked} />
      <Group title="Management decides" points={d.management_decides} />
      {d.note && <p className="text-xs text-muted-foreground">{d.note}</p>}
    </section>
  );
}

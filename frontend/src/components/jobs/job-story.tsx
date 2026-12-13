'use client';

import { useState } from 'react';
import Link from 'next/link';
import { useQuery } from '@tanstack/react-query';
import { useAuth } from '@/context/AuthContext';
import { authFetch } from '@/lib/api';
import { ago } from '@/lib/format';
import { pageLink } from '@/lib/links';
import type { Job } from './job-types';
import { T } from '@/components/t';

type Event = {
  at: string;
  kind: 'change' | 'comment' | 'note' | 'file' | 'mail' | string;
  who?: string | null;
  sentence: string;
  link?: string | null;
};
type Out = { total: number; events: Event[]; note?: string };

const KIND: Record<string, string> = { change: 'Change', comment: 'Comment', note: 'Note', file: 'File', mail: 'Email' };

/** Everything that happened on this job, newest first: milestones, comments, notes, files and mail that names it. One list, so nobody has to hop between tabs. */
export function JobStory({ job }: { job: Job }) {
  const { hasRole } = useAuth();
  const [all, setAll] = useState(false);
  const q = useQuery({
    queryKey: ['jobs', job.ref, 'timeline'],
    enabled: hasRole('VIEWER'),
    retry: false,
    queryFn: async () => {
      const res = await authFetch(`/api/v1/jobs/${encodeURIComponent(job.ref)}/timeline?limit=100`, { cache: 'no-store' }).catch(
        () => null,
      );
      return res?.ok ? ((await res.json().catch(() => null)) as Out | null) : null;
    },
  });
  if (!q.data) return null;
  const events = q.data.events ?? [];
  const shown = all ? events : events.slice(0, 8);
  return (
    <section className="grid gap-2 rounded-lg border bg-card p-4" aria-label="Everything that happened">
      <h2 className="text-sm font-semibold">
        Everything that happened <span className="font-normal text-muted-foreground">({q.data.total})</span>
      </h2>
      {events.length === 0 ? (
        <p className="text-[13px] text-muted-foreground">{q.data.note || 'Nothing has happened on this job yet.'}</p>
      ) : (
        <>
          <ol className="grid gap-1.5">
            {shown.map((e, i) => (
              <li key={i} className="flex flex-wrap items-baseline gap-x-2 text-[13px]">
                <span className="w-14 shrink-0 text-xs text-muted-foreground">{ago(e.at)}</span>
                <span className="shrink-0 rounded-full bg-muted px-2 py-0.5 text-[11px]">{KIND[e.kind] ?? e.kind}</span>
                <span className="min-w-0">{e.sentence}</span>
                {e.link && (
                  <Link href={pageLink(e.link)} className="text-xs underline underline-offset-2">
                    <T>Open</T>
                  </Link>
                )}
              </li>
            ))}
          </ol>
          {events.length > 8 && (
            <button type="button" className="justify-self-start text-xs underline underline-offset-2" onClick={() => setAll(!all)}>
              {all ? 'Show fewer' : `Show all ${events.length}`}
            </button>
          )}
        </>
      )}
    </section>
  );
}

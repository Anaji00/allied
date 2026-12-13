'use client';

import { useRouter } from 'next/navigation';
import { useMutation, useQuery } from '@tanstack/react-query';
import { toast } from 'sonner';
import { Loader2, Route } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { useAuth } from '@/context/AuthContext';
import { ask } from '@/lib/ask';
import { jobsCall, type Job } from './job-types';

/** On a quote request: go to its job (made the first time), where the whole path to the shipment is. Hidden until jobs are switched on. */
export function OpenJob({ rfqId }: { rfqId: number }) {
  const router = useRouter();
  const { hasRole } = useAuth();
  // Jobs being switched on is learned from the list route, so nothing is shown (or created) before then.
  const available = useQuery({
    queryKey: ['jobs', 'available'],
    queryFn: async () => (await jobsCall<unknown>('?limit=1')) !== null,
    retry: false,
    staleTime: 5 * 60_000,
  });
  type Preview = {
    will_create?: string[] | string | Record<string, unknown>;
    exists?: boolean;
    job_ref?: string | null;
    version?: string;
    confirm?: { label?: string; body?: Record<string, unknown> } | null;
  };
  async function go(again: boolean): Promise<{ ref: string } | null> {
    // First a preview: what would be made, or the job that already exists. Nothing is made until the person says yes.
    const prev = await jobsCall<Preview & Partial<Job>>(`/from-rfq/${rfqId}`, 'POST', { confirm: false });
    if (!prev) return null;
    if (prev.exists && prev.job_ref) return { ref: prev.job_ref };
    if (prev.will_create === undefined && prev.ref) return { ref: prev.ref };
    // The server describes what would be made as words, a list of words, or a small record of them: show each as one plain line.
    const wc = prev.will_create;
    const flat = (v: unknown): string[] =>
      v == null || v === ''
        ? []
        : Array.isArray(v)
          ? v.flatMap(flat)
          : typeof v === 'object'
            ? Object.values(v as object).flatMap(flat)
            : [String(v)];
    const lines =
      typeof wc === 'object' && wc && !Array.isArray(wc)
        ? Object.entries(wc).flatMap(([k, v]) => flat(v).map((t) => (/^(title|note)$/.test(k) ? t : `${k.replace(/_/g, ' ')}: ${t}`)))
        : flat(wc);
    const yes = await ask('Nothing is sent to the customer or a vendor.', {
      title: 'Make a job from this request?',
      yes: prev.confirm?.label ?? 'Make the job',
      no: 'Not yet',
      details: lines.length ? [{ heading: 'What will be made', lines }] : undefined,
    });
    if (!yes) return null;
    try {
      const made = await jobsCall<Job>(`/from-rfq/${rfqId}`, 'POST', prev.confirm?.body ?? { confirm: true, version: prev.version });
      return made ? { ref: made.ref } : null;
    } catch (e) {
      // The request changed while the question was open: look again once, so the person confirms what is true now.
      if (!again && e instanceof Error && /changed|preview again/i.test(e.message)) return go(true);
      throw e;
    }
  }
  const open = useMutation({
    mutationFn: () => go(false),
    onSuccess: (job) => job && router.push(`/jobs/${encodeURIComponent(job.ref)}`),
    onError: (e) => toast.error('The job couldn’t be made', { description: e.message }),
  });
  // Making a job from a request is a manager's step: others do not see the button.
  if (!available.data || !hasRole('MANAGER')) return null;
  return (
    <Button variant="outline" size="sm" className="justify-self-start" disabled={open.isPending} onClick={() => open.mutate()}>
      {open.isPending ? <Loader2 className="animate-spin" /> : <Route />} Make the job
    </Button>
  );
}

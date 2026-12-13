'use client';

import Link from 'next/link';
import { useQuery } from '@tanstack/react-query';
import { useAuth } from '@/context/AuthContext';
import { authFetch } from '@/lib/api';

/** Every company name by lowercase name, one shared read for the whole app. Empty when the list isn't there. */
function useCompanyIds() {
  const { hasRole } = useAuth();
  return useQuery({
    enabled: hasRole('OPERATOR'),
    queryKey: ['accounts', 'by-name'],
    retry: false,
    staleTime: 5 * 60_000,
    queryFn: async (): Promise<Record<string, string>> => {
      const res = await authFetch('/api/v1/accounts?limit=1000', { cache: 'no-store' }).catch(() => null);
      if (!res?.ok) return {};
      const body = (await res.json().catch(() => null)) as { items?: { id: string; name: string }[] } | null;
      return Object.fromEntries((body?.items ?? []).map((a) => [a.name.trim().toLowerCase(), String(a.id)]));
    },
  });
}

/**
 * A company's name that opens the company page, so any name on any screen is one click from everything about them.
 * A name that isn't on the list stays plain text.
 */
export function CompanyLink({ name, className }: { name?: string | null; className?: string }) {
  const ids = useCompanyIds();
  const text = name?.trim();
  if (!text) return null;
  const id = ids.data?.[text.toLowerCase()];
  if (!id) return <span className={className}>{text}</span>;
  return (
    <Link
      href={`/contacts/${encodeURIComponent(id)}`}
      className={`${className ?? ''} text-primary underline decoration-dotted underline-offset-2 hover:decoration-solid`}
      title="Open the company page"
    >
      {text}
    </Link>
  );
}

'use client';

import Link from 'next/link';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { useAuth } from '@/context/AuthContext';
import { authFetch } from '@/lib/api';

export type MailCompany = {
  account?: { id: string; name: string } | null;
  account_match?: 'matched' | 'maybe' | 'none' | string;
  matched_by?: string | null;
  candidates?: { id: string; name: string }[];
};

async function post(path: string, body: unknown) {
  const res = await authFetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  if (!res.ok) {
    const j = (await res.json().catch(() => null)) as { detail?: unknown } | null;
    throw new Error(typeof j?.detail === 'string' ? j.detail : `That didn’t work (${res.status}).`);
  }
}

/**
 * Which company a mail is from. A sure match shows the company; a "maybe" asks a person to confirm, and nothing is filed by itself.
 * Nothing shows when the server says nothing about it.
 */
export function MailCompanyChip({ mailId, m }: { mailId: number; m: MailCompany }) {
  const { hasRole } = useAuth();
  const client = useQueryClient();
  const refresh = () => void client.invalidateQueries({ queryKey: ['secretary-mail'] });
  const link = useMutation({
    mutationFn: (accountId: string) => post(`/api/v1/mail/${mailId}/link-account`, { account_id: accountId }),
    onSuccess: () => {
      toast.success('Filed under that company');
      refresh();
    },
    onError: (e) => toast.error('Not filed', { description: e.message }),
  });
  const unlink = useMutation({
    mutationFn: (rejection: boolean) => post(`/api/v1/mail/${mailId}/unlink`, { remember_rejection: rejection }),
    onSuccess: () => {
      toast.success('Taken off that company');
      refresh();
    },
    onError: (e) => toast.error('Not changed', { description: e.message }),
  });
  const canAct = hasRole('OPERATOR');
  const busy = link.isPending || unlink.isPending;
  if (m.account && m.account_match !== 'none') {
    return (
      <p className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
        From{' '}
        <Link href={`/contacts/${encodeURIComponent(m.account.id)}`} className="font-medium text-foreground underline underline-offset-2">
          {m.account.name}
        </Link>
        {canAct && (
          <Button size="xs" variant="ghost" disabled={busy} onClick={() => unlink.mutate(true)}>
            Not this company
          </Button>
        )}
      </p>
    );
  }
  if (m.account_match === 'maybe' && (m.candidates ?? []).length > 0) {
    return (
      <p className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
        Maybe from:
        {m.candidates!.map((c) =>
          canAct ? (
            <Button key={c.id} size="xs" variant="outline" disabled={busy} onClick={() => link.mutate(c.id)}>
              Yes, {c.name}
            </Button>
          ) : (
            <span key={c.id} className="font-medium text-foreground">
              {c.name}
            </span>
          ),
        )}
        {canAct && (
          <Button size="xs" variant="ghost" disabled={busy} onClick={() => unlink.mutate(true)}>
            None of these
          </Button>
        )}
      </p>
    );
  }
  return null;
}

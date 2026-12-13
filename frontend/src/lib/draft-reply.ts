import { needsAddress } from '@/lib/needs-address';
import { toast } from 'sonner';
import { sourceWords } from '@/lib/source-words';
import { authFetch } from '@/lib/api';

type DraftOut = {
  email_source?: string | null;
  drafted?: boolean;
  action_id?: string | number;
  note?: string;
  detail?: unknown;
  message?: string;
};

/**
 * "Draft a reply": the server writes the reply and saves it as a draft waiting for approval. Nothing is sent from here.
 * Says in plain words if it cannot be addressed yet or the outbound check refused it.
 */
export async function draftReply(
  source: 'email' | 'rfq' | 'vendor_job',
  id: string,
  go: (href: string) => void,
  /** Called with the server's sentence when there is no address to send to; the caller shows a box to type one. */
  onNeedsAddress?: (message: string) => void,
) {
  const res = await authFetch('/api/v1/ai/reply-draft', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ source, id }),
  }).catch(() => null);
  const out = (await res?.json().catch(() => null)) as DraftOut | null;
  const askedFor = typeof out?.detail === 'string' ? out.detail : (out?.note ?? out?.message ?? '');
  if (onNeedsAddress && needsAddress(out ? { ...out, drafted: out.drafted ?? false } : null, Boolean(res?.ok), askedFor)) {
    return onNeedsAddress(askedFor);
  }
  if (!res?.ok) {
    const why =
      typeof out?.detail === 'string' ? out.detail : res?.status === 429 ? 'The AI helper is busy. Try again in a few seconds.' : undefined;
    return toast.error('The reply was not drafted', { description: why });
  }
  if (!out?.drafted)
    return toast.warning('Not drafted yet', { description: out?.note ?? out?.message ?? 'There is no address to send it to yet.' });
  toast.success('Reply drafted', {
    description: `${out.email_source ? `Using the address from ${sourceWords(out.email_source)}. ` : ''}It waits for your OK. Nothing was sent.`,
    action: {
      label: 'Look at the draft',
      onClick: () =>
        go(out.action_id != null ? `/inbox?show=approvals&item=${encodeURIComponent(`drafts:${out.action_id}`)}` : '/inbox?show=approvals'),
    },
  });
}

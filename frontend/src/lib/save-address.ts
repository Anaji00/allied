import { authFetch } from '@/lib/api';

export type SaveAction = { label?: string; method?: string; path: string; body?: Record<string, unknown> };

/** Runs the "save this address" button the server handed back. Returns an error sentence, or null when it was saved. */
export async function saveAddress(action: SaveAction, who: { name?: string; email: string }): Promise<string | null> {
  const isContact = /\/customers\/quote-contact/.test(action.path);
  const send = async (extra: Record<string, unknown>) => {
    const body = isContact
      ? { ...(action.body ?? {}), name: (who.name ?? '').trim() || who.email, email: who.email.trim(), ...extra }
      : { ...(action.body ?? {}), text: who.email.trim(), ...extra };
    const res = await authFetch(action.path, {
      method: action.method ?? (isContact ? 'POST' : 'PATCH'),
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }).catch(() => null);
    const out = (await res?.json().catch(() => null)) as { detail?: unknown; added?: boolean; version?: string } | null;
    return { ok: Boolean(res?.ok), out };
  };
  let r = await send({});
  // The quote-contact route previews first and saves only when asked again with its version.
  if (r.ok && isContact && !r.out?.added) r = await send({ confirm: true, version: r.out?.version });
  if (!r.ok) return typeof r.out?.detail === 'string' ? r.out.detail : 'The address was not saved.';
  if (isContact && !r.out?.added) return 'The address was not saved.';
  return null;
}

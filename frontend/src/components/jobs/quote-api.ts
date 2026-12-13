import { authFetch } from '@/lib/api';

export const BASE = '/api/v1/quote-sheets';

export async function call<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
  const res = await authFetch(`${BASE}${path}`, {
    method,
    headers: body !== undefined ? { 'Content-Type': 'application/json' } : undefined,
    body: body !== undefined ? JSON.stringify(body) : undefined,
    cache: 'no-store',
  });
  const out = (await res.json().catch(() => null)) as (T & { detail?: unknown }) | null;
  if (res.status === 404) throw new Error('Quote sheets are not switched on yet. Tell your administrator.');
  if (!res.ok) throw new Error(typeof out?.detail === 'string' ? out.detail : `That didn’t work (${res.status}).`);
  return out as T;
}

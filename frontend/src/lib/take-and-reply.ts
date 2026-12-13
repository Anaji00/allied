/**
 * "Take it" on a quote request becomes "Take it and reply": one call claims it and makes the customer's reply as a draft (nothing is sent).
 * Any other action passes through unchanged.
 */
export function upgradeAction<T extends { label: string; method: string; path: string; body?: unknown }>(a: T): T;
export function upgradeAction<T extends { label: string; method: string; path: string; body?: unknown }>(
  a: T | null | undefined,
): T | null | undefined;
export function upgradeAction<T extends { label: string; method: string; path: string; body?: unknown }>(a: T | null | undefined) {
  if (!a) return a;
  const m = /^\/api\/v1\/records\/rfq\/([^/?]+)$/.exec(a.path);
  const field = (a.body as { field?: string } | undefined)?.field;
  if (a.label === 'Take it' && a.method === 'PATCH' && m && field === 'owner_email') {
    return { ...a, label: 'Take it and reply', method: 'POST', path: `/api/v1/rfqs/${m[1]}/take-and-reply`, body: undefined };
  }
  return a;
}

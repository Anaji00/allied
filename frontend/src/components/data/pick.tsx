'use client';

import { useId } from 'react';
import { useQuery } from '@tanstack/react-query';
import { NativeSelect } from '@/components/data/filters';
import { Input } from '@/components/ui/input';
import { useAuth } from '@/context/AuthContext';
import { authFetch } from '@/lib/api';
import { withEngineers } from '@/lib/engineers';

export type AppPerson = { email: string; name: string; role: string; label: string };

/** Everyone the app knows by name: the alert contacts (with their role) and every user. */
export async function fetchAppPeople(withContacts = true): Promise<AppPerson[]> {
  // The alert contacts list is for managers; below that it is skipped so no request is refused.
  const contacts = await (withContacts ? authFetch('/api/v1/alerts/contacts', { cache: 'no-store' }) : Promise.reject(new Error('skip')))
    .then((r) =>
      r.ok ? (r.json() as Promise<{ contacts?: { email: string; name?: string; role_tag?: string; active?: boolean }[] }>) : null,
    )
    .catch(() => null);
  const users = await authFetch('/api/v1/updates/people?q=', { cache: 'no-store' })
    .then((r) => (r.ok ? (r.json() as Promise<{ email: string; name?: string }[]>) : []))
    .catch(() => []);
  const byEmail = new Map<string, AppPerson>();
  const add = (email: string, name?: string, role?: string) => {
    const key = email.trim().toLowerCase();
    if (!key.includes('@')) return;
    const had = byEmail.get(key);
    const nm = (name || had?.name || '').trim();
    byEmail.set(key, { email, name: nm, role: (role || had?.role || '').toLowerCase(), label: nm ? `${nm} (${email})` : email });
  };
  (contacts?.contacts ?? []).filter((c) => c.active !== false).forEach((c) => add(c.email, c.name, c.role_tag));
  users.forEach((u) => add(u.email, u.name));
  return withEngineers([...byEmail.values()]);
}

export function useAppPeople() {
  const { hasRole } = useAuth();
  const full = hasRole('MANAGER');
  return useQuery({ queryKey: ['people', 'all', full], queryFn: () => fetchAppPeople(full), staleTime: 60_000, retry: false });
}

/** A person chosen from the list by name; engineers come first. Falls back to a plain email box if the app knows nobody. */
export function PersonSelect({
  value,
  onChange,
  none = 'Nobody yet',
  className,
  placeholder,
  area = 'general',
}: {
  value: string;
  onChange: (email: string) => void;
  none?: string;
  className?: string;
  placeholder?: string;
  /** In engineering areas the engineers come first; everywhere else leadership does. */
  area?: 'engineering' | 'general';
}) {
  const people = useAppPeople();
  const list = people.data ?? [];
  if (people.isSuccess && list.length === 0) {
    return (
      <Input
        type="email"
        className={className}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={placeholder ?? 'name@alliedweldingsystems.com'}
      />
    );
  }
  const known = list.some((p) => p.email.toLowerCase() === value.toLowerCase());
  const engineers = list.filter((p) => p.role === 'engineer');
  const leaders = list.filter((p) => p.role === 'leadership');
  const rest = list.filter((p) => p.role !== 'engineer' && p.role !== 'leadership');
  const option = (p: (typeof list)[number]) => (
    <option key={p.email || p.name} value={p.email} disabled={!p.email}>
      {p.label}
    </option>
  );
  const groups =
    area === 'engineering'
      ? ([
          ['Engineers', engineers],
          ['Leadership', leaders],
        ] as const)
      : ([
          ['Leadership', leaders],
          ['Engineers', engineers],
        ] as const);
  return (
    <NativeSelect className={className} value={value} onChange={(e) => onChange(e.target.value)}>
      <option value="">{people.isPending ? 'Loading people…' : none}</option>
      {value && !known && <option value={value}>{value}</option>}
      {groups.map(([label, group]) =>
        group.length > 0 ? (
          <optgroup key={label} label={label}>
            {group.map(option)}
          </optgroup>
        ) : null,
      )}
      {rest.length > 0 && (
        <optgroup label={engineers.length || leaders.length ? 'Everyone else' : 'People'}>
          {rest.map((p) => (
            <option key={p.email || p.name} value={p.email} disabled={!p.email}>
              {p.label}
            </option>
          ))}
        </optgroup>
      )}
    </NativeSelect>
  );
}

/** A text box that suggests names the app already knows as you type, but still lets you write a new one. */
export function SuggestInput({
  value,
  onChange,
  options,
  ...rest
}: { value: string; onChange: (v: string) => void; options: string[] } & Omit<
  React.ComponentProps<typeof Input>,
  'value' | 'onChange' | 'list'
>) {
  const id = useId();
  const unique = [...new Set(options.map((o) => o.trim()).filter(Boolean))].sort((a, b) => a.localeCompare(b));
  return (
    <>
      <Input {...rest} list={id} autoComplete="off" value={value} onChange={(e) => onChange(e.target.value)} />
      <datalist id={id}>
        {unique.map((o) => (
          <option key={o} value={o} />
        ))}
      </datalist>
    </>
  );
}

/** Customer names the app has seen on orders. */
export function useKnownCustomers() {
  const { hasRole } = useAuth();
  const canList = hasRole('OPERATOR');
  return useQuery({
    queryKey: ['known', 'customers', canList],
    queryFn: async (): Promise<string[]> => {
      // Every customer on the list, plus names that only appear on orders, so a typed name finds the one that already exists.
      const [orders, accounts, rfqs] = await Promise.all([
        authFetch('/api/v1/orders?view=all&limit=200&offset=0', { cache: 'no-store' }).catch(() => null),
        canList ? authFetch('/api/v1/accounts?kind=customer&limit=1000', { cache: 'no-store' }).catch(() => null) : Promise.resolve(null),
        authFetch('/api/v1/rfqs?limit=200', { cache: 'no-store' }).catch(() => null),
      ]);
      const names: string[] = [];
      if (accounts?.ok) {
        const body = (await accounts.json().catch(() => null)) as { items?: { name?: string | null }[] } | null;
        names.push(...(body?.items ?? []).map((a) => a.name ?? ''));
      }
      // Customers who so far only exist on a quote request, so the same name is not typed twice.
      if (rfqs?.ok) {
        const body = (await rfqs.json().catch(() => null)) as { rfqs?: { customer?: string | null }[] } | null;
        names.push(...(body?.rfqs ?? []).map((r) => r.customer ?? ''));
      }
      if (orders?.ok) {
        const body = (await orders.json().catch(() => null)) as { items?: { customer_name?: string | null }[] } | null;
        names.push(...(body?.items ?? []).map((o) => o.customer_name ?? ''));
      }
      return [...new Set(names.filter(Boolean))].sort((a, b) => a.localeCompare(b));
    },
    staleTime: 5 * 60_000,
    retry: false,
  });
}

export type CustomerSuggestion = {
  id: string;
  name: string;
  source: 'account' | 'quote_request' | 'job' | string;
  in_accounts?: boolean;
  email?: string | null;
  known_as?: string | null;
  add_to_contacts?: { label: string; method: string; path: string; body?: Record<string, unknown> } | null;
};

/** Names that match what is being typed: the customer list, other spellings, quote requests and jobs. Waits for two letters. */
export function useCustomerSuggest(text: string) {
  const q = text.trim();
  return useQuery({
    queryKey: ['customers', 'suggest', q],
    enabled: q.length >= 2,
    staleTime: 60_000,
    retry: false,
    queryFn: async (): Promise<CustomerSuggestion[]> => {
      const res = await authFetch(`/api/v1/customers/suggest?q=${encodeURIComponent(q)}&limit=8`, { cache: 'no-store' }).catch(() => null);
      if (!res?.ok) return [];
      return ((await res.json().catch(() => null)) as { items?: CustomerSuggestion[] } | null)?.items ?? [];
    },
  });
}

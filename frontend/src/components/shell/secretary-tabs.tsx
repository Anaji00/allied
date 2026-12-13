'use client';

import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { useAuth } from '@/context/AuthContext';
import { navLabel, useLanguage } from '@/lib/language';
import { cn } from '@/lib/utils';

// Only the two workspace sections not already in the 7-item left sidebar; avoids duplicating sidebar doors on Today, Email, Orders and Contacts.
const EXTRA_TABS: { href: string; label: string; also?: string[]; minRole?: 'OPERATOR' | 'MANAGER' }[] = [
  { href: '/logistics', label: 'Shipping', also: ['/shipments', '/carriers'] },
  { href: '/sales', label: 'Sales', minRole: 'OPERATOR' },
];

/** Quiet switcher for Shipping and Sales; hidden on pages already in the main sidebar so screens don't stack duplicate tab bars. */
export function SecretaryTabs() {
  const pathname = usePathname();
  const { hasRole } = useAuth();
  const { language } = useLanguage();
  const visible = EXTRA_TABS.filter((t) => !t.minRole || hasRole(t.minRole));
  const active = visible.some((t) => [t.href, ...(t.also ?? [])].some((h) => pathname === h || pathname.startsWith(`${h}/`)));
  // Shipping and Sales have no door in the seven-item menu, so the daily pages offer them as a quiet switcher too.
  const daily = ['/inbox', '/orders', '/contacts', '/secretary/mail', '/jobs'].some((h) => pathname === h || pathname.startsWith(`${h}/`));
  if (!active && !daily) return null;
  return (
    <nav aria-label="Also open" className="mb-3 flex flex-wrap items-center gap-x-4 text-xs text-muted-foreground">
      <span>Also open:</span>
      {visible.map((t) => {
        const on = [t.href, ...(t.also ?? [])].some((h) => pathname === h || pathname.startsWith(`${h}/`));
        return (
          <Link
            key={t.href}
            href={t.href}
            aria-current={on ? 'page' : undefined}
            className={cn('underline-offset-2 hover:underline', on ? 'font-medium text-foreground' : '')}
          >
            {navLabel(t.href, t.label, language)}
          </Link>
        );
      })}
    </nav>
  );
}

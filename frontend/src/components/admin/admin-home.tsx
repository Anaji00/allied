'use client';

import { EmptyState } from '@/components/data/states';
import { useSyncExternalStore, type ReactNode } from 'react';
import { RetireTestRecords } from './retire-test-records';
import { MaskingPreview } from '@/components/tools/masking-preview';
import Link from 'next/link';
import { ControlStatus } from './control-status';
import { DatabaseCheck } from './control-extras';
import { Nudge } from './nudge';
import { useAuth } from '@/context/AuthContext';
import { TranslationNote } from '@/components/shell/language-menu';

type Entry = { title: string; line: string; href: string; minRole?: 'OPERATOR' | 'MANAGER' };
const GROUPS: { name: string; entries: Entry[] }[] = [
  {
    name: 'Shipping',
    entries: [
      { title: 'Shipments', line: 'Freight on the way, and who it is waiting on.', href: '/logistics' },
      { title: 'Packing slips', line: 'The queue of slips to print or retry.', href: '/logistics?section=slips' },
      {
        title: 'Carriers and freight prices',
        line: 'Your own prices, when each was last checked, and live quotes.',
        href: '/logistics?section=carriers',
        minRole: 'OPERATOR',
      },
    ],
  },
  {
    name: 'Money and quality',
    entries: [
      {
        title: 'Sage files',
        line: 'Send orders to Sage, bring lists in, and see what went out.',
        href: '/orders?tab=sage',
        minRole: 'MANAGER',
      },
      { title: 'Mill certificates', line: 'Material test papers for each batch.', href: '/quality' },
      {
        title: 'Bills checked',
        line: 'Vendor bills compared with their purchase orders.',
        href: '/toolkit?tab=bills',
        minRole: 'OPERATOR',
      },
      {
        title: 'Test and duplicate orders',
        line: 'Orders that look like tests or copies. Only reports.',
        href: '/toolkit?tab=suspected',
        minRole: 'MANAGER',
      },
    ],
  },
  {
    name: 'Setup and records',
    entries: [
      {
        title: 'Sales & follow-ups',
        line: 'Repeat orders, follow-ups due today, and outreach drafts waiting for your OK.',
        href: '/sales?tab=leads',
        minRole: 'OPERATOR',
      },
      { title: 'Required forms', line: 'Which forms each kind of job needs.', href: '/health?tab=forms', minRole: 'MANAGER' },
      { title: 'Job templates', line: 'The steps a new job starts with.', href: '/health?tab=templates', minRole: 'MANAGER' },
      { title: 'People and alerts', line: 'Accounts, who gets told, and the daily summary.', href: '/alerts' },
      { title: 'Activity history', line: 'Who did what, and when.', href: '/admin/audit', minRole: 'MANAGER' },
    ],
  },
  {
    name: 'Automations',
    entries: [
      {
        title: 'Ready-made automations',
        line: 'Switch a rule off, ask-first or automatic, and see how often drafts were sent.',
        href: '/admin/automations',
      },
      { title: 'What runs by itself', line: 'Every automatic job and its mode.', href: '/health?tab=automation' },
      {
        title: 'monday changes waiting',
        line: 'Board edits waiting for a manager to review and send to monday.',
        href: '/health?tab=changes',
        minRole: 'OPERATOR',
      },
    ],
  },
  {
    name: 'System',
    entries: [
      { title: 'Health and backups', line: 'Is everything running, and when was the last backup.', href: '/health' },
      { title: 'monday.com link', line: 'Connection and read status.', href: '/health?tab=monday' },
    ],
  },
];

/** A tool card is a title and one line that opens when pressed, on every screen, so the page starts with what needs doing and not four forms. */
function Collapsed({ title, line, children }: { title: string; line: string; children: ReactNode }) {
  return (
    <details className="rounded-lg border bg-card">
      <summary className="grid cursor-pointer gap-0.5 p-3">
        <span className="text-sm font-medium">{title}</span>
        <span className="text-xs text-muted-foreground">{line}</span>
      </summary>
      <div className="p-3 pt-0">{children}</div>
    </details>
  );
}

/** The back office in one place: each card opens the screen that does the job. Nothing here is copied; it all links. */
export function AdminHome() {
  const { hasRole } = useAuth();
  if (!hasRole('MANAGER'))
    return <EmptyState title="Admin is for managers">Ask a manager if you need something changed here.</EmptyState>;
  return (
    <div className="grid min-w-0 gap-5">
      <p className="text-sm text-muted-foreground">The back office. Every card below opens the screen that does one thing.</p>
      <ControlStatus />
      <Collapsed title="Get something done" line="Nudge someone, or tell a group about a milestone.">
        <Nudge />
      </Collapsed>
      <Collapsed title="Check the database" line="Looks for broken records. Reports only.">
        <DatabaseCheck />
      </Collapsed>
      <Collapsed title="Retire test records" line="Take test data out of the live lists.">
        <RetireTestRecords />
      </Collapsed>
      <Collapsed title="Preview what gets hidden" line="See what a vendor would and would not see.">
        <MaskingPreview />
      </Collapsed>
      {GROUPS.map((g) => {
        const entries = g.entries.filter((e) => !e.minRole || hasRole(e.minRole));
        if (!entries.length) return null;
        return (
          <section key={g.name} className="grid gap-2" aria-label={g.name}>
            <h2 className="text-xs font-medium tracking-wide text-muted-foreground uppercase">{g.name}</h2>
            <ul className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
              {entries.map((e) => (
                <li key={e.title}>
                  <Link href={e.href} className="grid h-full gap-1 rounded-lg border bg-card p-3 hover:bg-muted/40">
                    <span className="text-sm font-medium">{e.title}</span>
                    <span className="text-xs text-muted-foreground">{e.line}</span>
                  </Link>
                </li>
              ))}
            </ul>
          </section>
        );
      })}
      <TranslationNote />
    </div>
  );
}

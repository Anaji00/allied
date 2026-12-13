'use client';

import Link from 'next/link';
import { T } from '@/components/t';
import { useAuth } from '@/context/AuthContext';

const ITEMS: { title: string; how: string; href: string; go: string; manager?: boolean }[] = [
  {
    title: 'Needs you',
    how: 'Today is one list of what is waiting on you. One quote shows once, even when several alerts are about it.',
    href: '/inbox',
    go: 'Open Today',
  },
  {
    title: 'Take it and reply',
    how: 'On a new quote request, one button takes it and writes the reply for you to read. If there is no email address, it asks for one.',
    href: '/inbox',
    go: 'Open Today',
  },
  {
    title: 'Draft a reply',
    how: 'On a request or an email, press Draft a reply. You read the draft and approve it. Nothing is sent by itself.',
    href: '/orders?tab=rfqs',
    go: 'Open quote requests',
  },
  {
    title: 'The job checklist',
    how: 'Every job shows its steps in order, what is done, what is ready, and why a step is skipped. Each ready step has one button.',
    href: '/jobs',
    go: 'Open the jobs',
  },
  {
    title: 'Make the job',
    how: 'When the customer’s PO arrives, one button shows what will be made, lets you pick a part if one is unclear, and makes the job and the sales order after you confirm.',
    href: '/orders?tab=rfqs',
    go: 'Open quote requests',
  },
  {
    title: 'Chase what is owed',
    how: 'People who owe us something are listed oldest first, with a button that writes the follow-up for you to send.',
    href: '/inbox?list=others&type=vendors',
    go: 'Open the chase list',
  },
  {
    title: 'Money owed',
    how: 'One quiet line on Today: who owes us and who we owe.',
    href: '/inbox',
    go: 'Open Today',
    manager: true,
  },
];

/** A short list of what changed, in plain words. */
export function WhatsNew() {
  const { hasRole } = useAuth();
  const items = ITEMS.filter((i) => !i.manager || hasRole('MANAGER'));
  return (
    <details className="rounded-lg border bg-card p-4" aria-label="What is new">
      <summary className="cursor-pointer text-sm font-semibold">
        <T>What’s new</T>
      </summary>
      <ul className="mt-2 grid gap-2">
        {items.map((i) => (
          <li key={i.title} className="flex flex-wrap items-start gap-3 text-[13px]">
            <span className="grid min-w-0 flex-1 gap-0.5">
              <span className="font-medium">
                <T>{i.title}</T>
              </span>
              <span className="text-xs text-muted-foreground">
                <T>{i.how}</T>
              </span>
            </span>
            <Link href={i.href} className="text-xs underline underline-offset-2">
              <T>{i.go}</T>
            </Link>
          </li>
        ))}
      </ul>
    </details>
  );
}

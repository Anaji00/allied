'use client';

import { Suspense, useEffect } from 'react';
import Link from 'next/link';
import { Search } from 'lucide-react';
import { markStep } from '@/lib/firstday';
import { parseAsStringLiteral, useQueryState } from 'nuqs';
import { BallView } from '@/components/ball/ball-view';
import { SectionTabs } from '@/components/data/filters';
import { RowsSkeleton } from '@/components/data/states';
import { T } from '@/components/t';
import { cn } from '@/lib/utils';
import { MineView } from '@/components/mine/mine-view';
import { useAuth } from '@/context/AuthContext';
import { ChaseHub } from './chase-hub';
import { useNeedAction } from './use-need-action';
import { MoneyOwed } from './money-owed';
import { CustomerStatus, SecretaryDay, WhatChanged } from './day-tools';
import { TodayView } from './today-view';

const SHOW = ['needs', 'mine', 'others', 'money'] as const;

const HINT: Record<string, string> = {
  others:
    'Quotes with no answer, vendors past their date, deliveries missing papers and parts to reorder. A kind that is not listed is all clear.',
  money: 'Vendor payments that are due and not yet paid. If nothing is listed, nothing is owed right now.',
};

/**
 * One place for "what needs a person today": what is waiting on you, your own day, who we are waiting on, and money. Email has its own door in the menu.
 * The old pages (My day, Who is it waiting on, Who owes us) open here.
 */
export function TodayHub() {
  const { hasRole } = useAuth();
  const [show, setShow] = useQueryState('list', parseAsStringLiteral(SHOW).withDefault('needs'));
  // Three doors: what needs you, who we are waiting on, and "More" (my own list and vendor payments).
  const inMore = show === 'mine' || show === 'money';
  const counts = useNeedAction();
  const tabs = [
    [
      'needs',
      <span key="n">
        <T>Needs you</T>
        {counts.notReady ? ' (…)' : counts.needYou ? ` (${counts.needYou})` : ''}
      </span>,
    ],
    [
      'others',
      <span
        key="o"
        title="Everything with someone else (vendors, customers) plus things waiting on us for their reply; the number to chase is part of it."
      >
        <span className="max-sm:hidden">
          <T>Waiting on others</T>
        </span>
        <span className="sm:hidden">
          <T>Waiting</T>
        </span>
        {counts.notReady ? ' (…)' : counts.waitingOthers ? ` (${counts.waitingOthers})` : ''}
        {!counts.notReady && counts.chase ? (
          <span className="ml-1.5 rounded-full bg-warn-soft px-1.5 py-px text-[11px] text-warn">{counts.chase} to chase</span>
        ) : null}
      </span>,
    ],
    ['more', <T key="m">More</T>],
  ] as const;
  const tabValue = inMore ? 'more' : show === 'others' ? 'others' : 'needs';
  const shown = show === 'money' && !hasRole('MANAGER') ? 'mine' : show;
  useEffect(() => markStep('today'), []);
  return (
    <div className="grid min-w-0 gap-4">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <SectionTabs
          label="Today"
          value={tabValue}
          onChange={(v) => void setShow(v === 'needs' ? null : v === 'more' ? 'mine' : (v as (typeof SHOW)[number]))}
          tabs={tabs}
        />
        {hasRole('MANAGER') && (
          <Link
            href="/health?tab=doing"
            className="mb-1.5 text-xs font-medium text-muted-foreground underline-offset-2 hover:text-foreground hover:underline"
          >
            How are we doing? →
          </Link>
        )}
      </div>
      {inMore && (
        <div role="group" aria-label="More" className="flex flex-wrap gap-2 text-[13px]">
          {([['mine', 'Mine'], ...(hasRole('MANAGER') ? ([['money', 'Vendor payments']] as const) : [])] as const).map(([k, label]) => (
            <button
              key={k}
              type="button"
              aria-pressed={shown === k}
              onClick={() => void setShow(k)}
              className={cn(
                'rounded-full border px-3 py-1',
                shown === k ? 'border-foreground bg-foreground text-background' : 'text-muted-foreground hover:text-foreground',
              )}
            >
              <T>{label}</T>
            </button>
          ))}
        </div>
      )}
      {HINT[shown] && (
        <p className="text-xs text-muted-foreground max-sm:hidden">
          <T>{HINT[shown]}</T>
        </p>
      )}
      <Suspense fallback={<RowsSkeleton rows={6} />}>
        {shown === 'needs' && (
          <div className="grid gap-4">
            {/* On a phone the list comes first; the order lookup waits below it. */}
            <div className="max-sm:order-2">
              <CustomerStatus />
            </div>
            <div className="min-w-0 max-sm:order-1">
              <TodayView />
            </div>
            {/* Managers see who owes what without opening anything. */}
            <div className="max-sm:order-3">
              <MoneyOwed />
            </div>
            {/* The one list comes first. Summaries of the same things, and what changed, wait behind one closed fold. */}
            <details className="rounded-lg border bg-card px-4 py-2 text-[13px] max-sm:order-4">
              <summary className="cursor-pointer font-medium">
                <T>More: what changed and who owes us</T>
              </summary>
              <div className="grid gap-4 pt-3">
                <WhatChanged />
                <SecretaryDay />
              </div>
            </details>
          </div>
        )}
        {shown === 'mine' && <MineView />}
        {shown === 'others' && (
          <div className="grid gap-4">
            <ChaseHub only="others" />
            <BallView />
          </div>
        )}
        {shown === 'money' && <ChaseHub only="money" />}
      </Suspense>
    </div>
  );
}

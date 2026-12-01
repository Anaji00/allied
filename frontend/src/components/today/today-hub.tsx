'use client';

import { Suspense } from 'react';
import { parseAsStringLiteral, useQueryState } from 'nuqs';
import { BallView } from '@/components/ball/ball-view';
import { SectionTabs } from '@/components/data/filters';
import { RowsSkeleton } from '@/components/data/states';
import { MineView } from '@/components/mine/mine-view';
import { MailQueue } from '@/components/secretary/mail-queue';
import { MailStatusBanner } from '@/components/secretary/mail-status';
import { useAuth } from '@/context/AuthContext';
import { ChaseHub } from './chase-hub';
import { TodayView } from './today-view';

const SHOW = ['needs', 'mine', 'others', 'money', 'mail'] as const;

const HINT: Record<string, string> = {
  others:
    'Quotes with no answer, vendors past their date, deliveries missing papers and parts to reorder. A kind that is not listed is all clear.',
  money: 'Vendor payments that are due and not yet paid. If nothing is listed, nothing is owed right now.',
};

/**
 * One place for "what needs a person today": what is waiting on you, your own day, who we are waiting on, money, and mail.
 * The old pages (My day, Who is it waiting on, Who owes us) open here.
 */
export function TodayHub() {
  const { hasRole } = useAuth();
  const [show, setShow] = useQueryState('list', parseAsStringLiteral(SHOW).withDefault('needs'));
  const tabs = [
    ['needs', 'Needs you'],
    ['mine', 'Mine'],
    ['others', 'Waiting on others'],
    ...(hasRole('MANAGER') ? ([['money', 'Money']] as const) : []),
    ...(hasRole('OPERATOR') ? ([['mail', 'Mail']] as const) : []),
  ] as const;
  const shown = tabs.some(([k]) => k === show) ? show : 'needs';
  return (
    <div className="grid min-w-0 gap-4">
      <SectionTabs label="Today" value={shown} onChange={(v) => void setShow(v === 'needs' ? null : v)} tabs={tabs} />
      {HINT[shown] && <p className="text-xs text-muted-foreground">{HINT[shown]}</p>}
      <Suspense fallback={<RowsSkeleton rows={6} />}>
        {shown === 'needs' && <TodayView />}
        {shown === 'mine' && <MineView />}
        {shown === 'others' && (
          <div className="grid gap-4">
            <BallView />
            <ChaseHub only="others" />
          </div>
        )}
        {shown === 'money' && <ChaseHub only="money" />}
        {shown === 'mail' && (
          <div className="grid gap-4">
            <MailStatusBanner />
            <MailQueue />
          </div>
        )}
      </Suspense>
    </div>
  );
}

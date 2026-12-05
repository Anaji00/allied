'use client';

import { parseAsStringLiteral, useQueryState } from 'nuqs';
import { TabsWithMore } from '@/components/data/tabs-more';
import { OldQuotes } from '@/components/today/old-quotes';
import { ReorderReminders } from '@/components/today/reorder-reminders';
import { Accounts } from './accounts';
import { Find } from './find';
import { Pipeline } from './pipeline';
import { Settings } from './settings';

const SECTIONS = ['history', 'pipeline', 'find', 'accounts', 'settings'] as const;

/**
 * The lead engine in one place: who to talk to next and why, a way to add people, the companies behind them, and the rules it follows.
 * Nothing here sends an email; every email is a draft that waits in Approvals.
 */
export function LeadsHome() {
  const [section, setSection] = useQueryState('lead', parseAsStringLiteral(SECTIONS).withDefault('history'));
  return (
    <div className="grid min-w-0 gap-4">
      <TabsWithMore
        label="Lead sections"
        show={2}
        moreLabel="More tools"
        value={section}
        onChange={(v) => void setSection(v === 'history' ? null : v)}
        tabs={[
          ['history', 'Repeat orders & open quotes'],
          ['pipeline', 'Pipeline'],
          ['find', 'Add leads'],
          ['accounts', 'Accounts'],
          ['settings', 'Settings'],
        ]}
      />
      {section === 'history' && (
        <div className="grid gap-4">
          <p className="text-[13px] text-muted-foreground">
            The best next customers are the ones you already serve: parts that will wear out soon, and quotes that never got an answer.
          </p>
          <ReorderReminders />
          <OldQuotes />
          <p className="text-xs text-muted-foreground">
            Nothing above? Then there is nothing to follow up. To look for new customers,{' '}
            <button type="button" className="underline underline-offset-2" onClick={() => void setSection('find')}>
              open Add leads
            </button>
            .
          </p>
        </div>
      )}
      {section === 'pipeline' && <Pipeline />}
      {section === 'find' && <Find />}
      {section === 'accounts' && <Accounts />}
      {section === 'settings' && <Settings />}
    </div>
  );
}

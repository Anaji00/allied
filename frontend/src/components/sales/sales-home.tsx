'use client';

import { parseAsStringLiteral, useQueryState } from 'nuqs';
import { SectionTabs } from '@/components/data/filters';
import { LeadsHome } from '@/components/leads/leads-home';
import { SavingsCalculator, UpgradeProposal } from './leads-view';
import { WearView } from './wear-view';

const SECTIONS = ['leads', 'wear', 'calculators'] as const;

/** Prospects and outreach, and equipment wear with replacement quotes: kept apart from the order work. */
export function SalesHome() {
  const [tab, setTab] = useQueryState('tab', parseAsStringLiteral(SECTIONS).withDefault('leads'));
  return (
    <div className="grid min-w-0 gap-4">
      <SectionTabs
        label="Sales sections"
        value={tab}
        onChange={(v) => void setTab(v === 'leads' ? null : v)}
        tabs={[
          ['leads', 'Leads'],
          ['wear', 'Wear & quotes'],
          ['calculators', 'Calculators'],
        ]}
      />
      {tab === 'leads' && <LeadsHome />}
      {tab === 'wear' && <WearView />}
      {tab === 'calculators' && (
        <div className="grid gap-6">
          <SavingsCalculator />
          <UpgradeProposal />
        </div>
      )}
    </div>
  );
}

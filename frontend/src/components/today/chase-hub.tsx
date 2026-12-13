'use client';

import { Suspense } from 'react';
import { parseAsStringLiteral, useQueryState } from 'nuqs';
import { SectionTabs } from '@/components/data/filters';
import { RowsSkeleton } from '@/components/data/states';
import { AfterDelivery } from './after-delivery';
import { CertsToChase } from './certs-to-chase';
import { ChaseView } from './chase-view';
import { OldQuotes } from './old-quotes';
import { PaymentsDue } from './payments-due';
import { ReorderReminders } from './reorder-reminders';
import { VendorAsks } from './vendor-asks';
import { VendorPayments } from './vendor-payments';
import { VendorsLate } from './vendors-late';

const TYPES = ['all', 'quotes', 'vendors', 'money', 'delivery', 'reorders'] as const;
type Type = (typeof TYPES)[number];
const LABEL = {
  all: 'Everything',
  quotes: 'Quotes',
  vendors: 'Vendors',
  money: 'Money',
  delivery: 'Delivery',
  reorders: 'Reorders',
} as const;

/** Everyone we are waiting on, in one place with a type filter. A kind with nothing in it shows nothing. */
export function ChaseHub({ only }: { only: 'money' | 'others' }) {
  const [typeParam, setType] = useQueryState('type', parseAsStringLiteral(TYPES).withDefault('all'));
  // Money has its own chip on Today, so the rest are "waiting on others"; the money chip shows only the money boxes.
  const kinds: readonly Type[] = only === 'money' ? ['money'] : ['quotes', 'vendors', 'delivery', 'reorders'];
  const type: Type = only === 'money' ? 'money' : typeParam === 'money' ? 'all' : typeParam;
  const on = (t: Type) => (only === 'money' ? t === 'money' : (type === 'all' && kinds.includes(t)) || type === t);
  const otherTabs: readonly Type[] = ['all', 'quotes', 'vendors', 'delivery', 'reorders'];
  return (
    <div className="grid min-w-0 gap-4">
      {only === 'others' && (
        <SectionTabs
          label="What to chase"
          value={type}
          onChange={(t) => void setType(t === 'all' ? null : t)}
          tabs={otherTabs.map((t) => [t, LABEL[t]] as const)}
        />
      )}
      {on('vendors') && (
        <>
          <Suspense fallback={<RowsSkeleton rows={6} />}>
            <ChaseView audience="vendor" />
          </Suspense>
          <VendorAsks />
          <VendorsLate hideEmpty={only === 'money' || type === 'all'} />
        </>
      )}
      {on('money') && (
        <>
          <PaymentsDue hideEmpty={false} />
          <VendorPayments />
        </>
      )}
      {on('delivery') && (
        <>
          <AfterDelivery hideEmpty={only === 'money' || type === 'all'} />
          <CertsToChase hideEmpty={only === 'money' || type === 'all'} />
        </>
      )}
      {on('reorders') && <ReorderReminders />}
      {on('quotes') && (
        <>
          <Suspense fallback={<RowsSkeleton rows={6} />}>
            <ChaseView audience="other" />
          </Suspense>
          <OldQuotes hideEmpty={only === 'money' || type === 'all'} />
        </>
      )}
    </div>
  );
}

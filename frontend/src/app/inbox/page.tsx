import { SecretaryTabs } from '@/components/shell/secretary-tabs';
import { Suspense } from 'react';
import { RowsSkeleton } from '@/components/data/states';
import { TodayHub } from '@/components/today/today-hub';

export const metadata = { title: 'Today' };

// Everything that needs a person, in one place with chips: what is waiting on you, your own day, who we are waiting on, money and mail.
export default function InboxPage() {
  return (
    <>
      <SecretaryTabs />
      <Suspense fallback={<RowsSkeleton />}>
        <TodayHub />
      </Suspense>
    </>
  );
}

import { Suspense } from 'react';
import { RowsSkeleton } from '@/components/data/states';
import { HowAreWeDoing } from '@/components/admin/how-are-we-doing';
import { AdminTabs } from '@/components/shell/admin-tabs';

export const metadata = { title: 'How are we doing?' };

export default function Page() {
  return (
    <>
      <AdminTabs />
      <Suspense fallback={<RowsSkeleton rows={6} />}>
        <HowAreWeDoing />
      </Suspense>
    </>
  );
}

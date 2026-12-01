import { Suspense } from 'react';
import { RowsSkeleton } from '@/components/data/states';
import { AdminTabs } from '@/components/shell/admin-tabs';
import { AssistantView } from '@/components/tools/assistant-view';

export const metadata = { title: 'Toolkit' };

export default function Page() {
  return (
    <>
      <AdminTabs />
      <Suspense fallback={<RowsSkeleton rows={6} />}>
        <AssistantView />
      </Suspense>
    </>
  );
}

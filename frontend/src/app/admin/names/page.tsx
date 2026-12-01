import { Suspense } from 'react';
import { RowsSkeleton } from '@/components/data/states';
import { CompanyNamesTool } from '@/components/organize/company-names';
import { AdminTabs } from '@/components/shell/admin-tabs';

export const metadata = { title: 'Names to tidy' };

export default function Page() {
  return (
    <>
      <AdminTabs />
      <Suspense fallback={<RowsSkeleton rows={6} />}>
        <CompanyNamesTool />
      </Suspense>
    </>
  );
}

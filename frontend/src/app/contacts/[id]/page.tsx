import { Suspense } from 'react';
import { RowsSkeleton } from '@/components/data/states';
import { SecretaryTabs } from '@/components/shell/secretary-tabs';
import { CompanyPage } from '@/components/contacts/company-page';

export const metadata = { title: 'Company' };

export default function Page() {
  return (
    <>
      <SecretaryTabs />
      <Suspense fallback={<RowsSkeleton rows={6} />}>
        <CompanyPage />
      </Suspense>
    </>
  );
}

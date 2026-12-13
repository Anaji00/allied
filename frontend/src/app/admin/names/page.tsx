import { Suspense } from 'react';
import { RowsSkeleton } from '@/components/data/states';
import { CompanyNamesTool } from '@/components/organize/company-names';
import { AdminTabs } from '@/components/shell/admin-tabs';
import { Hint } from '@/components/data/hint';

export const metadata = { title: 'Names to tidy' };

export default function Page() {
  return (
    <>
      <AdminTabs />
      <p className="mb-3 flex items-center gap-1 text-[13px] text-muted-foreground">
        The same company typed two ways counts as two. Fix them here. <Hint term="namesToTidy" label="names to tidy" />
      </p>
      <Suspense fallback={<RowsSkeleton rows={6} />}>
        <CompanyNamesTool />
      </Suspense>
    </>
  );
}

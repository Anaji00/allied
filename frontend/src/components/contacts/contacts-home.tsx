'use client';

import { useEffect } from 'react';
import { useRouter } from 'next/navigation';
import { parseAsStringLiteral, useQueryState } from 'nuqs';
import { SectionTabs } from '@/components/data/filters';
import { VendorsView } from '@/components/vendors/vendors-view';
import { VendorContacts } from '@/components/organize/vendor-contacts';
import { Suppliers } from '@/components/orders/order-tabs';
import { ContactsList } from './contacts-list';

// Two tabs. The old addresses (customers, vendors, suppliers) still open the right place, and the names tool has moved to Admin.
const SECTIONS = ['companies', 'people', 'names', 'customers', 'vendors', 'suppliers', 'vendor_jobs'] as const;
type Kind = 'customers' | 'vendors' | 'forwarders' | 'suppliers';
const ONE_ROW = [
  ['customers', 'Customers'],
  ['vendors', 'Vendors'],
  ['forwarders', 'Forwarders'],
  ['people', 'People'],
] as const;

/** The companies and people Allied deals with, in two tabs: Companies (customers, vendors, forwarders, vendor terms) and People. */
export function ContactsHome() {
  const [section, setSection] = useQueryState('section', parseAsStringLiteral(SECTIONS).withDefault('companies'));
  const [kindParam, setKind] = useQueryState('kind', parseAsStringLiteral(['customers', 'vendors', 'forwarders', 'suppliers'] as const));
  const legacy = section === 'customers' || section === 'vendors' || section === 'suppliers' ? section : null;
  const tab: 'companies' | 'people' | 'vendor_jobs' =
    section === 'vendor_jobs' ? 'vendor_jobs' : legacy || section === 'names' ? 'companies' : (section as 'companies' | 'people');
  const kind: Kind = legacy ?? kindParam ?? 'customers';
  const router = useRouter();
  useEffect(() => {
    if (section === 'names') router.replace('/admin/names');
  }, [section, router]);
  return (
    <div className="grid min-w-0 gap-4">
      {/* One row of choices. Vendor terms is a small link under Vendors so it does not need a tab of its own. */}
      <SectionTabs
        label="Contacts"
        value={tab === 'people' ? 'people' : tab === 'vendor_jobs' || kind === 'suppliers' ? 'vendors' : kind}
        onChange={(k) => {
          if (k === 'people') {
            void setKind(null);
            void setSection('people');
            return;
          }
          void setSection(null);
          void setKind(k === 'customers' ? null : (k as Kind));
        }}
        tabs={ONE_ROW}
      />
      {tab === 'companies' && (
        <>
          {(kind === 'vendors' || kind === 'suppliers') && (
            <div className="flex flex-wrap gap-1.5" role="group" aria-label="Vendor view">
              {(
                [
                  ['vendors', 'Vendor directory'],
                  ['suppliers', 'Vendor terms & payment'],
                ] as const
              ).map(([k, label]) => (
                <button
                  key={k}
                  type="button"
                  aria-pressed={kind === k}
                  onClick={() => void setKind(k)}
                  className={`rounded-full border px-3 py-1 text-xs ${
                    kind === k ? 'border-foreground bg-foreground text-background' : 'text-muted-foreground hover:text-foreground'
                  }`}
                >
                  {label}
                </button>
              ))}
              <button
                type="button"
                onClick={() => void setSection('vendor_jobs' as (typeof SECTIONS)[number])}
                className="rounded-full border px-3 py-1 text-xs text-muted-foreground hover:text-foreground"
              >
                Late & open vendor jobs
              </button>
            </div>
          )}
          {kind === 'customers' && <ContactsList kind="customer" />}
          {kind === 'vendors' && <ContactsList kind="vendor" />}
          {kind === 'forwarders' && <ContactsList kind="carrier" />}
          {kind === 'suppliers' && <Suppliers />}
        </>
      )}
      {tab === 'people' && <VendorContacts />}
      {(section as string) === 'vendor_jobs' && (
        <div className="grid gap-3">
          <button
            type="button"
            className="justify-self-start text-xs text-muted-foreground underline-offset-2 hover:text-foreground hover:underline"
            onClick={() => {
              void setSection(null);
              void setKind('vendors');
            }}
          >
            ← Back to vendor directory
          </button>
          <VendorsView />
        </div>
      )}
    </div>
  );
}

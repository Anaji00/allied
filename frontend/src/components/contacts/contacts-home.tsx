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
const SECTIONS = ['companies', 'people', 'names', 'customers', 'vendors', 'suppliers'] as const;
type Kind = 'customers' | 'vendors' | 'forwarders' | 'suppliers';
const KINDS: readonly (readonly [Kind, string])[] = [
  ['customers', 'Customers'],
  ['vendors', 'Vendors'],
  ['forwarders', 'Forwarders'],
  ['suppliers', 'Vendor terms'],
];
const TABS = [
  ['companies', 'Companies'],
  ['people', 'People'],
] as const;

/** The companies and people Allied deals with, in two tabs: Companies (customers, vendors, forwarders, vendor terms) and People. */
export function ContactsHome() {
  const [section, setSection] = useQueryState('section', parseAsStringLiteral(SECTIONS).withDefault('companies'));
  const [kindParam, setKind] = useQueryState('kind', parseAsStringLiteral(['customers', 'vendors', 'forwarders', 'suppliers'] as const));
  const legacy = section === 'customers' || section === 'vendors' || section === 'suppliers' ? section : null;
  const tab: 'companies' | 'people' = legacy || section === 'names' ? 'companies' : (section as 'companies' | 'people');
  const kind: Kind = legacy ?? kindParam ?? 'customers';
  const router = useRouter();
  useEffect(() => {
    if (section === 'names') router.replace('/admin/names');
  }, [section, router]);
  return (
    <div className="grid min-w-0 gap-4">
      <SectionTabs
        label="Contacts sections"
        value={tab}
        onChange={(s) => {
          void setKind(null);
          void setSection(s === 'companies' ? null : s);
        }}
        tabs={TABS}
      />
      {tab === 'companies' && (
        <>
          <SectionTabs
            label="Kind of company"
            value={kind}
            onChange={(k) => {
              void setSection(null);
              void setKind(k === 'customers' ? null : k);
            }}
            tabs={KINDS}
          />
          {kind === 'customers' && <ContactsList kind="customer" />}
          {kind === 'vendors' && <VendorsView />}
          {kind === 'forwarders' && <ContactsList kind="carrier" />}
          {kind === 'suppliers' && <Suppliers />}
        </>
      )}
      {tab === 'people' && <VendorContacts />}
    </div>
  );
}

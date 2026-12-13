'use client';

import { SuggestInput } from '@/components/data/pick';
/** Our own shop and stock are on the supplier list for the books, but nobody asks them for a price. */
export const isInternalVendor = (name: string) => /internal|shop services|in-house/i.test(name);
import { useSuppliers } from '@/components/orders/use-orders';

/** A vendor name box that suggests the suppliers the app already knows, and still lets you type a new one. */
export function VendorInput({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const suppliers = useSuppliers();
  return (
    <SuggestInput
      value={value}
      onChange={onChange}
      options={(suppliers.data ?? []).filter((s) => !isInternalVendor(s.name)).map((s) => s.name)}
    />
  );
}

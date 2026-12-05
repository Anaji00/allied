'use client';

import { useEffect } from 'react';
import { useRouter } from 'next/navigation';
import { HomePage } from '@/components/home/home-page';

/**
 * The home page. Old links with ?section=shipments still land on Shipping.
 */
export function JobsEntry() {
  const router = useRouter();
  useEffect(() => {
    // Old links (?section=projects or shipments) land on the right place instead of an empty page, preserving query filters.
    const params = new URLSearchParams(window.location.search);
    const section = params.get('section');
    const q = params.get('q');
    const isNew = params.get('new');
    if (section === 'shipments') {
      const next = new URLSearchParams();
      if (isNew) next.set('new', isNew);
      if (q) next.set('q', q);
      router.replace(next.size ? `/logistics?${next.toString()}` : '/logistics');
    }
  }, [router]);
  return <HomePage />;
}

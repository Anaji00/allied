'use client';

import { useT } from '@/lib/language';

/** A fixed English phrase shown in the person's language: <T>Cancel</T>. Only whole phrases; a missing translation stays English. */
export function T({ children }: { children: string }) {
  const t = useT();
  return <>{t(children)}</>;
}

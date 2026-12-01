import { redirect } from 'next/navigation';

// Folded into Today: the old address still works.
export default function Page() {
  redirect('/inbox?list=others');
}

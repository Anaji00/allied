import { redirect } from 'next/navigation';

// Folded into Today (Waiting on others, and Money): the old address still works, and so does its type filter.
export default async function Page({ searchParams }: { searchParams: Promise<{ type?: string }> }) {
  const { type } = await searchParams;
  if (type === 'money') redirect('/inbox?list=money');
  redirect(type && type !== 'all' ? `/inbox?list=others&type=${encodeURIComponent(type)}` : '/inbox?list=others');
}

import { redirect } from 'next/navigation';

// Today is the start page. The old "Start here" tiles are still at /secretary/start.
export default function Page() {
  redirect('/inbox');
}

import { redirect } from 'next/navigation';

// Home is Today: what is waiting on you. Jobs and the monday boards are one page, the second menu item.
export default function Home() {
  redirect('/inbox');
}

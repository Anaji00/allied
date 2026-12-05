/** The server names some pages by their old addresses. This gives the screen that opens them today; anything else is used as it comes. */
const PAGES: Record<string, string> = {
  '/rfqs': '/orders?tab=rfqs',
  '/vendors': '/contacts?section=vendors',
  '/payments': '/inbox?list=money',
  '/my-day': '/inbox?list=mine',
  '/ball': '/inbox?list=others',
  '/chase': '/inbox?list=others',
  '/purchase-orders': '/orders',
  '/shipments': '/logistics',
};

export function pageLink(link: string): string {
  const bare = link.split('?')[0];
  return PAGES[bare] ?? link;
}

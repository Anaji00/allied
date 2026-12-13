/** The last few records a person opened, kept in this browser only, so the search box can offer them before anything is typed. */
const KEY = 'allied.recent';
export type Recent = { label: string; href: string; kind: string };

export function readRecent(): Recent[] {
  try {
    const list = JSON.parse(localStorage.getItem(KEY) ?? '[]') as Recent[];
    return Array.isArray(list) ? list.filter((r) => r && typeof r.href === 'string' && typeof r.label === 'string').slice(0, 8) : [];
  } catch {
    return [];
  }
}

export function rememberRecent(item: Recent) {
  try {
    const list = [item, ...readRecent().filter((r) => r.href !== item.href)].slice(0, 8);
    localStorage.setItem(KEY, JSON.stringify(list));
  } catch {
    // A private window refuses storage; the list is then simply empty.
  }
}

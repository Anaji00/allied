/** The five first-day steps tick themselves when the person does them. The ticks live in this browser only. */
export const FIRST_DAY_KEY = 'allied.firstday';
export const FIRST_DAY_EVENT = 'allied:firstday';

export function readFirstDay(): string[] {
  try {
    const v = JSON.parse(localStorage.getItem(FIRST_DAY_KEY) ?? '[]');
    return Array.isArray(v) ? v.filter((x): x is string => typeof x === 'string') : [];
  } catch {
    return [];
  }
}

export function markStep(id: 'today' | 'job' | 'search' | 'edit' | 'ask') {
  try {
    const done = readFirstDay();
    if (done.includes(id)) return;
    localStorage.setItem(FIRST_DAY_KEY, JSON.stringify([...done, id]));
    window.dispatchEvent(new Event(FIRST_DAY_EVENT));
  } catch {
    // A private window refuses storage; the step simply stays unticked.
  }
}

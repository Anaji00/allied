export type AskOptions = {
  yes?: string;
  no?: string;
  title?: string;
  /** Lines shown under the question in a folded list, e.g. what would be made and what is skipped. */
  details?: { heading: string; lines: string[] }[];
};
type Pending = { message: string; options: AskOptions; resolve: (yes: boolean) => void };

let listener: ((p: Pending) => void) | null = null;
export const onAsk = (fn: ((p: Pending) => void) | null) => {
  listener = fn;
};

/**
 * Ask a plain yes-or-no question in the app's own dialog. Resolves true only when the person presses the yes button.
 * Without a dialog mounted it falls back to the browser's own question box, so a question is never skipped.
 */
export function ask(message: string, options: AskOptions = {}): Promise<boolean> {
  if (!listener) return Promise.resolve(typeof window !== 'undefined' ? window.confirm(message) : false);
  return new Promise((resolve) => listener!({ message, options, resolve }));
}

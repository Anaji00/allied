import type { ReactNode } from 'react';
import { Button } from '@/components/ui/button';
import { Skeleton } from '@/components/ui/skeleton';

export function EmptyState({ title, children, action }: { title: string; children?: ReactNode; action?: ReactNode }) {
  return (
    <div className="grid justify-items-center gap-1.5 px-6 py-12 text-center">
      <p className="text-sm font-medium">{title}</p>
      {children && <p className="max-w-sm text-sm text-pretty text-muted-foreground">{children}</p>}
      {action && <div className="pt-2">{action}</div>}
    </div>
  );
}

/** What failed, in plain words, and a way to try again. */
export function ErrorState({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const raw = error instanceof Error ? error.message : 'Something went wrong.';
  const message = /401/.test(raw)
    ? 'Your session expired. Sign in again to continue.'
    : /403/.test(raw)
      ? 'You don’t have permission to view this. Ask a manager if you need access.'
      : /404|not found/i.test(raw)
        ? 'This isn’t here any more, or it isn’t switched on yet. Go back and try another one.'
        : /429|too many/i.test(raw)
          ? 'That was a lot of requests at once. Wait a minute, then try again.'
          : /\(5\d\d\)|failed to fetch|network|timed? ?out|load failed/i.test(raw)
            ? 'The server didn’t respond. Your work is safe. Try again, or tell your administrator if it keeps happening.'
            : /^[{\[]|traceback|exception|undefined|null/i.test(raw.trim())
              ? 'Something went wrong on our side. Try again, or tell your administrator if it keeps happening.'
              : raw;
  return (
    <div role="alert" className="grid justify-items-center gap-2 px-6 py-10 text-center">
      <p className="text-sm font-medium text-bad">Couldn’t load this.</p>
      <p className="max-w-prose text-sm text-muted-foreground">{message}</p>
      {onRetry && (
        <Button variant="outline" size="sm" onClick={onRetry}>
          Try again
        </Button>
      )}
    </div>
  );
}

export function RowsSkeleton({ rows = 6 }: { rows?: number }) {
  return (
    <div className="grid gap-2 p-3" aria-busy="true" aria-label="Loading">
      {Array.from({ length: rows }, (_, i) => (
        <Skeleton key={i} className="h-8 w-full" />
      ))}
    </div>
  );
}

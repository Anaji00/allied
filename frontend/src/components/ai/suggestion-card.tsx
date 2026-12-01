'use client';

import { useState } from 'react';
import { Sparkles } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { cn } from '@/lib/utils';

/**
 * How every AI output looks in the app: a card marked "AI suggestion, check it", the text, and the line it came from beside it.
 * It is only ever a suggestion: nothing happens until a person presses Accept, and Dismiss throws it away.
 */
export function SuggestionCard({
  title,
  children,
  source,
  sourceLabel = 'Where this came from',
  onAccept,
  acceptLabel = 'Accept',
  onDismiss,
  busy,
  className,
}: {
  title?: string;
  children: React.ReactNode;
  /** The original words the suggestion was made from, shown on one tap so a person can check it. */
  source?: string | null;
  sourceLabel?: string;
  onAccept?: () => void;
  acceptLabel?: string;
  onDismiss?: () => void;
  busy?: boolean;
  className?: string;
}) {
  const [showSource, setShowSource] = useState(false);
  return (
    <div className={cn('grid gap-2 rounded-md border border-info/40 bg-info-soft/40 p-3 text-[13px]', className)}>
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <span className="inline-flex items-center gap-1 rounded-full bg-info-soft px-2 py-0.5 font-medium text-info">
          <Sparkles className="size-3" aria-hidden /> AI suggestion, check it
        </span>
        {title && <span className="font-medium text-foreground">{title}</span>}
      </div>
      <div>{children}</div>
      {source && (
        <div className="grid gap-1">
          <button
            type="button"
            className="justify-self-start text-xs text-muted-foreground underline underline-offset-2"
            aria-expanded={showSource}
            onClick={() => setShowSource((s) => !s)}
          >
            {showSource ? 'Hide' : 'Show'} {sourceLabel.toLowerCase()}
          </button>
          {showSource && <blockquote className="border-l-2 pl-3 text-xs whitespace-pre-line text-muted-foreground">{source}</blockquote>}
        </div>
      )}
      {(onAccept || onDismiss) && (
        <div className="flex flex-wrap gap-2">
          {onAccept && (
            <Button size="xs" disabled={busy} onClick={onAccept}>
              {acceptLabel}
            </Button>
          )}
          {onDismiss && (
            <Button size="xs" variant="ghost" disabled={busy} onClick={onDismiss}>
              Dismiss
            </Button>
          )}
        </div>
      )}
    </div>
  );
}

'use client';

import { Suspense } from 'react';
import Link from 'next/link';
import { ArrowRight } from 'lucide-react';
import { BoardsView } from '@/components/boards/boards-view';
import { RowsSkeleton } from '@/components/data/states';
import { ProjectsView } from '@/components/projects/projects-view';
import { useNeedAction } from '@/components/today/use-need-action';
import { cn } from '@/lib/utils';

/**
 * The jobs page, which holds the monday boards too: the jobs and their milestones first (what is behind, designs to submit and review), the monday boards beneath,
 * and one thin line on top that says how many things need you and opens Today.
 */
export function HomePage() {
  const { count, critical } = useNeedAction();
  return (
    <div className="grid min-w-0 gap-6">
      <Link
        href="/inbox"
        className={cn(
          'flex min-h-11 items-center gap-2 rounded-lg border px-3 py-2 text-[13px] hover:bg-muted/40',
          count > 0 && (critical ? 'border-bad/40 bg-bad-soft/30' : 'border-warn/40 bg-warn-soft/30'),
        )}
      >
        <span className="font-medium">
          {count > 0 ? `${count} thing${count === 1 ? '' : 's'} need${count === 1 ? 's' : ''} you` : 'Nothing is waiting on you'}
        </span>
        <span className="ml-auto inline-flex items-center gap-1 text-xs text-muted-foreground">
          Open Today <ArrowRight className="size-3.5" aria-hidden />
        </span>
      </Link>
      <section className="grid gap-3" aria-label="Jobs and milestones">
        <Suspense fallback={<RowsSkeleton rows={6} />}>
          <ProjectsView />
        </Suspense>
      </section>
      <section className="grid gap-3 border-t pt-4" aria-label="monday boards">
        <div>
          <h2 className="text-sm font-semibold">Boards</h2>
          <p className="text-xs text-muted-foreground">
            The monday boards, with the app’s own Jobs board first. Changes you make wait here until a manager sends them to monday.
          </p>
        </div>
        <Suspense fallback={<RowsSkeleton rows={8} />}>
          <BoardsView />
        </Suspense>
      </section>
    </div>
  );
}

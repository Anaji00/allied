'use client';

import { translate, useLanguage, type LangCode } from '@/lib/language';
import { cn } from '@/lib/utils';

type Tile = {
  key: string;
  label: string;
  count: number;
  tone?: 'bad' | 'warn';
};

const GREET: Record<LangCode, [string, string, string]> = {
  en: ['Good morning', 'Good afternoon', 'Good evening'],
  vi: ['Chào buổi sáng', 'Chào buổi chiều', 'Chào buổi tối'],
  zh: ['早上好', '下午好', '晚上好'],
};
const LOCALE: Record<LangCode, string> = { en: 'en-US', vi: 'vi-VN', zh: 'zh-CN' };

const hello = (lang: LangCode, d = new Date()) => {
  const h = d.getHours();
  const idx = h < 12 ? 0 : h < 18 ? 1 : 2;
  return GREET[lang][idx];
};

/**
 * The top of the Inbox: a quiet greeting and four big numbers that are also the filter.
 * One glance says what needs you; one tap shows just that.
 */
export function TodayHeader({
  name,
  tiles,
  value,
  onPick,
  state = 'ready',
}: {
  name: string;
  tiles: Tile[];
  value: string;
  onPick: (key: string) => void;
  /** Until everything has been read, the page says it is still checking and never says "All clear". */
  state?: 'loading' | 'partial' | 'ready';
}) {
  const { language } = useLanguage();
  const first = name.split(/[\s@]/)[0];
  const total = tiles[0]?.count ?? 0;
  const today = new Date().toLocaleDateString(LOCALE[language], {
    weekday: 'long',
    month: 'long',
    day: 'numeric',
  });
  return (
    <header className="grid min-w-0 gap-4">
      <div className="grid gap-0.5">
        <h2 className="text-xl font-semibold tracking-tight sm:text-2xl">
          {hello(language)}
          {first ? `, ${first[0].toUpperCase()}${first.slice(1)}` : ''}
        </h2>
        <p className="text-sm text-muted-foreground">
          {today} ·{' '}
          {state === 'loading'
            ? 'Checking what needs you…'
            : total === 0 && state === 'partial'
              ? 'Still checking some things.'
              : total === 0
                ? translate('All clear.', language)
                : total === 1
                  ? '1 thing needs you.'
                  : `${total} things need you.`}
        </p>
      </div>
      <div role="tablist" aria-label="Show" className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        {tiles.map((t) => {
          const on = value === t.key;
          return (
            <button
              key={t.key}
              role="tab"
              type="button"
              aria-selected={on}
              onClick={() => onPick(t.key)}
              className={cn(
                'group grid min-w-0 gap-1 rounded-2xl border bg-card px-4 py-3 text-left transition-all',
                'hover:-translate-y-px hover:shadow-sm focus-visible:ring-2 focus-visible:ring-ring outline-none',
                on ? 'border-foreground/60 shadow-sm ring-1 ring-foreground/10' : 'border-border',
              )}
            >
              <span
                className={cn(
                  'text-3xl leading-none font-semibold tracking-tight tabular-nums transition-colors',
                  t.count > 0 && t.tone === 'bad' && 'text-bad',
                  t.count > 0 && t.tone === 'warn' && 'text-warn',
                  t.count === 0 && 'text-muted-foreground/60',
                )}
              >
                {t.count}
              </span>
              <span className={cn('text-xs', on ? 'font-medium text-foreground' : 'text-muted-foreground')}>
                {translate(t.label, language)}
              </span>
            </button>
          );
        })}
      </div>
    </header>
  );
}

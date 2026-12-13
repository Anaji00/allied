'use client';

import { useEffect } from 'react';
import { Languages } from 'lucide-react';
import { T } from '@/components/t';
import { DropdownMenuGroup, DropdownMenuLabel, DropdownMenuRadioGroup, DropdownMenuRadioItem } from '@/components/ui/dropdown-menu';
import { useAuth } from '@/context/AuthContext';
import { useLanguage, type LangCode } from '@/lib/language';

/** The language choice inside the account menu. Hidden until the server supports languages. */
export function LanguageMenuGroup() {
  const { available, language, options, set } = useLanguage();
  if (!available) return null;
  return (
    <DropdownMenuGroup>
      <DropdownMenuLabel className="flex items-center gap-1.5">
        <Languages className="size-3.5" /> <T>Language</T>
      </DropdownMenuLabel>
      <DropdownMenuRadioGroup value={language} onValueChange={(v) => set(v as LangCode)}>
        {options.map((o) => (
          <DropdownMenuRadioItem key={o.code} value={o.code}>
            {o.label}
            {o.code !== 'en' && <span className="ml-1.5 rounded bg-warn-soft px-1 text-[10px] text-warn">draft translation</span>}
          </DropdownMenuRadioItem>
        ))}
      </DropdownMenuRadioGroup>
    </DropdownMenuGroup>
  );
}

/** For Admin: says plainly that the Vietnamese and Mandarin words are a draft until a native reader approves them. */
export function TranslationNote() {
  const { hasRole } = useAuth();
  if (!hasRole('ADMIN')) return null;
  return (
    <p role="note" className="rounded-md bg-warn-soft px-3 py-2 text-[13px] text-warn">
      Vietnamese and Mandarin on the daily screens are a draft translation, not yet checked by a native reader. Ask someone who reads each
      language to go through them before staff rely on them. The developer can change the words when a reader sends corrections.
    </p>
  );
}

const ASKED = 'allied.language.asked';

/**
 * First use: no dialog on top of Today. The language is taken from the browser (Chinese, Vietnamese, else English) once,
 * and the person can change it any time in the account menu, under Language.
 */
export function LanguagePrompt() {
  const { available, language, set } = useLanguage();
  useEffect(() => {
    if (!available) return;
    try {
      if (localStorage.getItem(ASKED)) return;
      localStorage.setItem(ASKED, '1');
    } catch {
      // Private windows refuse storage: then it is skipped rather than tried every time.
      return;
    }
    const tag = (navigator.language || 'en').toLowerCase();
    const pick: LangCode = tag.startsWith('zh') ? 'zh' : tag.startsWith('vi') ? 'vi' : 'en';
    if (pick !== language) set(pick);
  }, [available, language, set]);
  return null;
}

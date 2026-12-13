'use client';

import { useState } from 'react';
import { Loader2, Sparkles, Undo2 } from 'lucide-react';
import { toast } from 'sonner';
import { authFetch } from '@/lib/api';

type Mode = 'email' | 'note' | 'incoming';
type Op = 'polish' | 'shorter' | 'firmer' | 'friendlier' | 'formal' | 'spelling' | 'status' | 'missing' | 'zh' | 'vi' | 'en';

const CHIP =
  'inline-flex h-6 items-center gap-1 rounded-full border bg-background px-2 text-[11px] font-medium text-muted-foreground hover:border-foreground/40 hover:text-foreground disabled:opacity-40';

/**
 * Compact 1-click inline LLM helper bar for reply dialogs, new drafts, and call/job notes.
 * Uses Allied's existing /api/v1/ai/email/draft and /api/v1/ai/translate routes.
 * Never sends anything; keeps an instant 1-click Undo so staff can always revert.
 */
export function InlineAiBar({
  text,
  onChange,
  onSubject,
  mode = 'email',
  recipient = '',
  audience = '',
  job,
  orderRef,
  rfqId,
}: {
  text: string;
  onChange: (next: string) => void;
  onSubject?: (next: string) => void;
  mode?: Mode;
  recipient?: string;
  audience?: string;
  /** With a job, order or quote request the bar can also add the order status or ask for what is missing. */
  job?: string;
  orderRef?: string;
  rfqId?: string;
}) {
  const [busy, setBusy] = useState<Op | null>(null);
  const [prev, setPrev] = useState<string | null>(null);
  const disabled = busy !== null || text.trim().length < 4;

  async function run(op: Op) {
    const raw = text.trim();
    if (raw.length < 4) return;
    setBusy(op);
    try {
      if (op === 'zh' || op === 'vi' || op === 'en') {
        const source = op === 'en' ? (/[\u4e00-\u9fff]/.test(raw) ? 'zh' : 'vi') : 'en';
        const res = await authFetch('/api/v1/ai/translate', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ text: raw, source, target: op }),
        });
        const out = (await res.json().catch(() => null)) as { detail?: string; result?: { translation?: string; text?: string } } | null;
        if (!res.ok) throw new Error(typeof out?.detail === 'string' ? out.detail : `AI helper unavailable (${res.status})`);
        const translated = out?.result?.translation ?? out?.result?.text;
        if (!translated) throw new Error('No translation returned.');
        setPrev(text);
        onChange(translated);
        toast.success(
          op === 'en'
            ? 'Translated to English'
            : op === 'zh'
              ? 'Translated to Mandarin (review before sending)'
              : 'Translated to Vietnamese (review before sending)',
        );
        return;
      }

      // The server does these: it keeps customer and vendor details apart, checks the text, and says in plain words if it refuses.
      if (
        mode === 'email' &&
        (op === 'shorter' || op === 'friendlier' || op === 'formal' || op === 'spelling' || op === 'status' || op === 'missing')
      ) {
        const aud = ['customer', 'vendor', 'forwarder', 'internal'].includes(audience) ? audience : 'customer';
        const path =
          op === 'status' ? '/api/v1/ai/reply-add-status' : op === 'missing' ? '/api/v1/ai/reply-ask-missing' : '/api/v1/ai/rewrite';
        const body =
          op === 'status'
            ? { text: raw, ...(orderRef ? { order_ref: orderRef } : { job }) }
            : op === 'missing'
              ? { text: raw, ...(rfqId ? { rfq_id: rfqId } : { job }) }
              : { text: raw, op, audience: aud, job };
        const res = await authFetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
        const out = (await res.json().catch(() => null)) as {
          detail?: unknown;
          text?: string;
          changed?: boolean;
          note?: string;
          missing?: string[];
        } | null;
        if (res.status === 404 && (op === 'shorter' || op === 'friendlier' || op === 'formal' || op === 'spelling')) {
          // An older server without the rewrite route: carry on with the browser-built prompt below.
        } else {
          if (res.status === 429) throw new Error('The AI helper is busy. Wait a few seconds and try again.');
          if (!res.ok) throw new Error(typeof out?.detail === 'string' ? out.detail : `Not available (${res.status})`);
          const same =
            out?.changed === false ||
            !out?.text ||
            out.text.trim() === raw ||
            (op === 'missing' && (out.missing ?? []).length === 0 && out.changed !== true);
          if (same) {
            toast.info(op === 'missing' ? 'Nothing seems to be missing' : 'No change made', { description: out?.note });
            return;
          }
          setPrev(text);
          onChange(out!.text!.trim());
          toast.success(op === 'status' ? 'Order status added' : op === 'missing' ? 'Questions added' : 'Draft updated', {
            description: 'Read it before approving. Nothing was sent.',
          });
          return;
        }
      }

      const instruction =
        mode === 'note'
          ? `Clean up these rough internal office/shop notes into a clear, concise 2-4 sentence summary. Keep all exact PO numbers, part numbers, dates, and names. Do not invent facts:\n\n${raw}`
          : op === 'shorter'
            ? `Rewrite this email to be shorter and direct (3-4 crisp sentences max). Keep every fact, PO number, and date:\n\n${raw}`
            : op === 'friendlier'
              ? `Rewrite this email in a warmer, friendlier tone. Keep every fact, PO number, and date:\n\n${raw}`
              : op === 'formal'
                ? `Rewrite this email in a more formal, professional tone. Keep every fact, PO number, and date:\n\n${raw}`
                : op === 'spelling'
                  ? `Fix only the spelling and grammar of this email. Do not change the wording, facts, numbers or dates:\n\n${raw}`
                  : op === 'firmer'
                    ? `Rewrite this email with a polite but firm follow-up tone asking for a clear date/confirmation. Keep every fact, PO number, and date:\n\n${raw}`
                    : `Turn these rough notes or draft into a clear, polite, professional email for Allied Welding Systems. Keep every fact, PO number, and date and do not invent details:\n\n${raw}`;

      const kind =
        audience === 'vendor' || op === 'firmer' ? 'supplier_chaser' : audience === 'forwarder' ? 'delivery_update' : 'general_reply';

      const res = await authFetch('/api/v1/ai/email/draft', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          kind,
          facts: instruction,
          language: 'en',
          recipient: recipient.trim(),
        }),
      });
      const out = (await res.json().catch(() => null)) as {
        detail?: string;
        result?: { subject?: string; body?: string; draft?: string; text?: string };
      } | null;
      if (!res.ok) throw new Error(typeof out?.detail === 'string' ? out.detail : `AI helper unavailable (${res.status})`);
      const nextBody = out?.result?.body ?? out?.result?.draft ?? out?.result?.text;
      if (!nextBody) throw new Error('The AI helper returned an empty draft.');
      setPrev(text);
      onChange(nextBody.trim());
      if (onSubject && out?.result?.subject) onSubject(out.result.subject.trim());
      toast.success(mode === 'note' ? 'Note cleaned up' : 'Draft updated (review before sending)');
    } catch (e) {
      toast.error('AI helper did not run', { description: e instanceof Error ? e.message : 'Check AI engine status in Admin.' });
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="flex flex-wrap items-center gap-1.5 pt-0.5" role="group" aria-label="AI writing helpers">
      {mode === 'incoming' ? (
        <>
          <button
            type="button"
            disabled={disabled}
            onClick={() => void run('en')}
            className={CHIP}
            title="Translate vendor reply to English"
          >
            {busy === 'en' ? <Loader2 className="size-3 animate-spin" /> : <Sparkles className="size-3" />}→ English
          </button>
          <button
            type="button"
            disabled={disabled}
            onClick={() => void run('shorter')}
            className={CHIP}
            title="Summarize key dates and facts"
          >
            {busy === 'shorter' && <Loader2 className="size-3 animate-spin" />}
            Summarize
          </button>
        </>
      ) : (
        <button type="button" disabled={disabled} onClick={() => void run('polish')} className={CHIP}>
          {busy === 'polish' ? <Loader2 className="size-3 animate-spin" /> : <Sparkles className="size-3" />}
          {mode === 'note' ? 'Clean up note' : 'Polish'}
        </button>
      )}
      {mode === 'email' && (
        <>
          <button type="button" disabled={disabled} onClick={() => void run('shorter')} className={CHIP}>
            {busy === 'shorter' && <Loader2 className="size-3 animate-spin" />}
            Shorter
          </button>
          <button type="button" disabled={disabled} onClick={() => void run('firmer')} className={CHIP}>
            {busy === 'firmer' && <Loader2 className="size-3 animate-spin" />}
            Firmer
          </button>
          <button type="button" disabled={disabled} onClick={() => void run('friendlier')} className={CHIP}>
            {busy === 'friendlier' && <Loader2 className="size-3 animate-spin" />}
            Friendlier
          </button>
          <button type="button" disabled={disabled} onClick={() => void run('formal')} className={CHIP}>
            {busy === 'formal' && <Loader2 className="size-3 animate-spin" />}
            More formal
          </button>
          <button type="button" disabled={disabled} onClick={() => void run('spelling')} className={CHIP}>
            {busy === 'spelling' && <Loader2 className="size-3 animate-spin" />}
            Fix spelling
          </button>
          <button type="button" disabled={disabled} onClick={() => void run('zh')} className={CHIP} title="Translate to Mandarin">
            {busy === 'zh' && <Loader2 className="size-3 animate-spin" />}→ 中文
          </button>
          <button type="button" disabled={disabled} onClick={() => void run('vi')} className={CHIP} title="Translate to Vietnamese">
            {busy === 'vi' && <Loader2 className="size-3 animate-spin" />}→ Tiếng Việt
          </button>
        </>
      )}
      {mode === 'email' && (orderRef || job) && (
        <button
          type="button"
          disabled={disabled}
          onClick={() => void run('status')}
          className={CHIP}
          title="Adds one sentence on where the order is"
        >
          {busy === 'status' && <Loader2 className="size-3 animate-spin" />}
          Add the order status
        </button>
      )}
      {mode === 'email' && (rfqId || job) && (
        <button
          type="button"
          disabled={disabled}
          onClick={() => void run('missing')}
          className={CHIP}
          title="Asks for what the request does not say yet"
        >
          {busy === 'missing' && <Loader2 className="size-3 animate-spin" />}
          Ask for what’s missing
        </button>
      )}
      {prev !== null && (
        <button
          type="button"
          onClick={() => {
            onChange(prev);
            setPrev(null);
          }}
          className={CHIP}
        >
          <Undo2 className="size-3" /> Undo
        </button>
      )}
    </div>
  );
}

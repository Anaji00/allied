'use client';

import { useState } from 'react';
import Link from 'next/link';
import { Loader2 } from 'lucide-react';
import { toast } from 'sonner';
import { Button, buttonVariants } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import { ToneBadge } from '@/components/data/tone-badge';
import { Field } from '@/components/data/filters';
import { InlineAiBar } from '@/components/ai/inline-ai-bar';
import { editDraft } from '@/lib/assistant-api';
import { T } from '@/components/t';

export type Draft = {
  source: 'rule' | 'ai' | 'template';
  rule?: string | null;
  to: string;
  subject: string;
  body: string;
  action_id?: string | number | null;
  note?: string | null;
  /** What the mail is about, when a person confirmed it or the mail names it. Lets the writing tools add the order status or ask for what is missing. */
  related?: {
    job_id?: number | string | null;
    job_ref?: string | null;
    rfq_id?: number | string | null;
    rfq_number?: string | null;
  } | null;
};

const SOURCE: Record<Draft['source'], string> = {
  rule: 'Written from a rule',
  ai: 'Written by the AI helper',
  template: 'Plain template',
};

/** Shows the reply the app wrote, lets you tweak it in place, and links to Drafts to send. Nothing is sent here. */
export function ReplyDialog({ draft, onClose }: { draft: Draft | null; onClose: () => void }) {
  const [subject, setSubject] = useState(draft?.subject ?? '');
  const [body, setBody] = useState(draft?.body ?? '');
  const [saving, setSaving] = useState(false);

  // A new draft replaces what was being typed (set during render, which React allows, instead of in an effect).
  const [shown, setShown] = useState(draft);
  if (shown !== draft) {
    setShown(draft);
    setSubject(draft?.subject ?? '');
    setBody(draft?.body ?? '');
  }

  const canEdit = Boolean(draft?.action_id);
  const dirty = draft != null && (subject !== draft.subject || body !== draft.body);

  async function save() {
    if (!draft?.action_id) return;
    setSaving(true);
    try {
      await editDraft(String(draft.action_id), { subject, body });
      toast.success('Draft saved');
    } catch (e) {
      toast.error('Couldn’t save the draft', { description: e instanceof Error ? e.message : undefined });
    } finally {
      setSaving(false);
    }
  }

  return (
    <Dialog open={Boolean(draft)} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-w-lg">
        {draft && (
          <>
            <DialogHeader>
              <DialogTitle>Reply waiting for your OK</DialogTitle>
              <DialogDescription>
                Nothing has been sent yet. Edit the wording below, then open Drafts when you’re ready to send.
              </DialogDescription>
            </DialogHeader>
            <div className="grid gap-2.5 text-[13px]">
              <div className="flex flex-wrap items-center gap-2">
                <ToneBadge tone={draft.source === 'ai' ? 'info' : 'neutral'}>{SOURCE[draft.source]}</ToneBadge>
                {draft.rule && <span className="text-xs text-muted-foreground">Rule: {draft.rule}</span>}
              </div>
              {draft.note && <p className="text-xs text-muted-foreground">{draft.note}</p>}
              <p>
                <span className="text-muted-foreground">To </span>
                {draft.to || 'Nobody yet'}
              </p>
              {canEdit ? (
                <>
                  <Field label="Subject">
                    <Input value={subject} onChange={(e) => setSubject(e.target.value)} />
                  </Field>
                  <Field label="Message">
                    <Textarea rows={7} value={body} onChange={(e) => setBody(e.target.value)} />
                    <InlineAiBar
                      text={body}
                      onChange={setBody}
                      onSubject={setSubject}
                      mode="email"
                      recipient={draft.to}
                      audience="customer"
                    />
                  </Field>
                </>
              ) : (
                <>
                  <p className="font-medium">{draft.subject}</p>
                  <pre className="max-h-64 overflow-auto rounded-md bg-muted/50 p-3 font-sans text-[13px] whitespace-pre-wrap">
                    {draft.body || 'No text yet. Open it in Drafts to write it.'}
                  </pre>
                </>
              )}
            </div>
            <DialogFooter>
              <Button variant="ghost" onClick={onClose}>
                <T>Close</T>
              </Button>
              {canEdit && dirty && (
                <Button variant="outline" disabled={saving} onClick={() => void save()}>
                  {saving && <Loader2 className="animate-spin" />} <T>Save changes</T>
                </Button>
              )}
              <Link href="/secretary/mail?filter=drafts" className={buttonVariants()}>
                Review &amp; send in Drafts
              </Link>
            </DialogFooter>
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}

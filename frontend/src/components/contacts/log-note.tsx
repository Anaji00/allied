'use client';

import { useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import { Loader2 } from 'lucide-react';
import { Field } from '@/components/data/filters';
import { T } from '@/components/t';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Textarea } from '@/components/ui/textarea';
import { InlineAiBar } from '@/components/ai/inline-ai-bar';
import { useAuth } from '@/context/AuthContext';
import { authFetch } from '@/lib/api';

const KINDS = [
  ['call', 'A phone call'],
  ['meeting', 'A meeting'],
  ['note', 'A note'],
] as const;

/** Writes down a call, meeting or note on a company so it shows in "What has happened". Nothing is sent to anyone. */
export function LogNote({ accountId, name }: { accountId: string; name: string }) {
  const { hasRole } = useAuth();
  const client = useQueryClient();
  const [open, setOpen] = useState(false);
  const [kind, setKind] = useState<(typeof KINDS)[number][0]>('call');
  const [text, setText] = useState('');
  const save = useMutation({
    mutationFn: async () => {
      const res = await authFetch(`/api/v1/accounts/${encodeURIComponent(accountId)}/notes`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ kind, text: text.trim() }),
      });
      const body = (await res.json().catch(() => null)) as { detail?: unknown } | null;
      if (!res.ok) throw new Error(typeof body?.detail === 'string' ? body.detail : `That didn’t save (${res.status}).`);
    },
    onSuccess: () => {
      toast.success('Written down', { description: `It shows under what has happened with ${name}.` });
      setText('');
      setOpen(false);
      void client.invalidateQueries({ queryKey: ['account'] });
    },
    onError: (e) => toast.error('It was not saved', { description: e.message }),
  });
  if (!hasRole('OPERATOR')) return null;
  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        className="inline-flex min-h-9 items-center rounded-md border px-3 text-[13px] font-medium hover:bg-muted"
      >
        Log a call or note
      </button>
      {open && (
        <Dialog open onOpenChange={(o) => !o && !save.isPending && setOpen(false)}>
          <DialogContent className="sm:max-w-md">
            <DialogHeader>
              <DialogTitle>Log a call or note: {name}</DialogTitle>
              <DialogDescription>Write what was said. It is kept on the company page. Nothing is sent to anyone.</DialogDescription>
            </DialogHeader>
            <div className="flex gap-1.5" role="group" aria-label="What kind">
              {KINDS.map(([k, label]) => (
                <Button key={k} type="button" size="sm" variant={kind === k ? 'default' : 'outline'} onClick={() => setKind(k)}>
                  {label}
                </Button>
              ))}
            </div>
            <Field label="What happened">
              <Textarea rows={4} maxLength={4000} value={text} onChange={(e) => setText(e.target.value)} />
              <InlineAiBar text={text} onChange={setText} mode="note" />
            </Field>
            <DialogFooter>
              <Button variant="ghost" disabled={save.isPending} onClick={() => setOpen(false)}>
                <T>Cancel</T>
              </Button>
              <Button disabled={!text.trim() || save.isPending} onClick={() => save.mutate()}>
                {save.isPending && <Loader2 className="animate-spin" />} <T>Save</T>
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      )}
    </>
  );
}

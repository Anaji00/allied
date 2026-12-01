'use client';

import { useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import { Loader2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Textarea } from '@/components/ui/textarea';
import { authFetch } from '@/lib/api';

const GROUPS: Record<string, string> = {
  leadership: 'leadership',
  leader: 'leadership',
  manager: 'leadership',
  engineer: 'engineer',
  engineering: 'engineer',
  operations: 'operations',
  ops: 'operations',
  staff: 'staff',
  office: 'staff',
};
const EMAIL = /^[^\s@,]+@[^\s@,]+\.[^\s@,]+$/;

type Row = { name: string; email: string; role_tag: string };

/** Lines like "Doug Smith, doug@allied.com, engineer" become people who get told. Nothing is sent to them; they only start to receive alerts. */
function read(text: string): { rows: Row[]; problems: string[] } {
  const rows: Row[] = [];
  const problems: string[] = [];
  text
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter(Boolean)
    .forEach((line, i) => {
      const parts = line.split(/[,\t;]/).map((p) => p.trim());
      const email = parts.find((p) => EMAIL.test(p));
      const name = parts.find((p) => p && p !== email && !GROUPS[p.toLowerCase()]);
      const group = parts.map((p) => GROUPS[p.toLowerCase()]).find(Boolean) ?? 'staff';
      if (!email) problems.push(`Line ${i + 1}: no email address found.`);
      else if (!name) problems.push(`Line ${i + 1}: no name found.`);
      else rows.push({ name, email: email.toLowerCase(), role_tag: group });
    });
  return { rows, problems };
}

export function BringInPeople() {
  const client = useQueryClient();
  const [open, setOpen] = useState(false);
  const [text, setText] = useState('');
  const { rows, problems } = read(text);
  const save = useMutation({
    mutationFn: async () => {
      const failed: string[] = [];
      for (const r of rows) {
        const res = await authFetch('/api/v1/alerts/contacts', {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ ...r, channels: ['email'], daily_summary: false, active: true }),
        });
        if (!res.ok) failed.push(r.name);
      }
      return failed;
    },
    onSuccess: (failed) => {
      void client.invalidateQueries({ queryKey: ['alerts', 'contacts'] });
      if (failed.length) toast.error(`Not saved: ${failed.join(', ')}`);
      else {
        toast.success(`${rows.length} ${rows.length === 1 ? 'person' : 'people'} will now be told about alerts`);
        setText('');
        setOpen(false);
      }
    },
    onError: (e) => toast.error('Not saved', { description: e.message }),
  });
  if (!open)
    return (
      <div>
        <Button size="sm" variant="outline" onClick={() => setOpen(true)}>
          Bring in people from a list
        </Button>
      </div>
    );
  return (
    <section className="grid gap-2 rounded-lg border bg-card p-4" aria-label="Bring in people from a list">
      <h3 className="text-sm font-semibold">Bring in people from a list</h3>
      <p className="text-xs text-muted-foreground">
        One person per line: name, email, and (if you like) a group: leadership, engineer, operations or staff. They get alerts by email.
        You can change how each one is told afterwards.
      </p>
      <Textarea
        rows={5}
        value={text}
        placeholder={'Doug Smith, doug@example.com, engineer\nAthish Rao, athish@example.com, operations'}
        onChange={(e) => setText(e.target.value)}
      />
      {text.trim() && (
        <p className="text-xs">
          {rows.length} {rows.length === 1 ? 'person' : 'people'} ready.
          {problems.map((p) => (
            <span key={p} className="block text-warn">
              {p}
            </span>
          ))}
        </p>
      )}
      <div className="flex gap-2">
        <Button size="sm" disabled={rows.length === 0 || save.isPending} onClick={() => save.mutate()}>
          {save.isPending && <Loader2 className="animate-spin" />} Add {rows.length || ''} {rows.length === 1 ? 'person' : 'people'}
        </Button>
        <Button size="sm" variant="ghost" onClick={() => setOpen(false)}>
          Cancel
        </Button>
      </div>
    </section>
  );
}

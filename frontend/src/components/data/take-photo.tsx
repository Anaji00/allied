'use client';

import { useEffect, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import { Camera, Loader2 } from 'lucide-react';
import { Field } from '@/components/data/filters';
import { authFetch } from '@/lib/api';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { useT } from '@/lib/language';
import { uploadFiles } from './item-files';
import type { ItemType } from './updates-panel';

const KINDS = [
  ['crate-photo', 'Crate photo'],
  ['delivery-paper', 'Delivery paper'],
  ['freight-invoice', 'Freight invoice'],
  ['other', 'Something else'],
] as const;
const LONGEST = 2000;
const TOO_BIG_IN = 40 * 1024 * 1024;

class PhotoError extends Error {}

/**
 * Turn whatever the camera gave into a JPEG of a sensible size. iPhones can save HEIC, and the server does not take it, so the picture is
 * redrawn here. A picture this browser cannot read is refused with a sentence that says what to do.
 */
async function toJpeg(file: File, maxBytes: number): Promise<Blob> {
  if (!file.type.startsWith('image/')) throw new PhotoError('That is not a picture. Use “Add files” for documents.');
  if (file.size > TOO_BIG_IN) throw new PhotoError('That picture is very large. Take it again at a lower quality, or use a smaller one.');
  let bitmap: ImageBitmap;
  try {
    bitmap = await createImageBitmap(file, { imageOrientation: 'from-image' });
  } catch {
    throw new PhotoError(
      'This phone saved the picture in a format that cannot be read here. In the camera settings choose “Most Compatible”, then take it again.',
    );
  }
  const scale = Math.min(1, LONGEST / Math.max(bitmap.width, bitmap.height));
  const canvas = document.createElement('canvas');
  canvas.width = Math.max(1, Math.round(bitmap.width * scale));
  canvas.height = Math.max(1, Math.round(bitmap.height * scale));
  canvas.getContext('2d')?.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  bitmap.close();
  for (const quality of [0.8, 0.65, 0.5]) {
    const blob = await new Promise<Blob | null>((res) => canvas.toBlob(res, 'image/jpeg', quality));
    if (blob && blob.size <= maxBytes) return blob;
  }
  throw new PhotoError('The picture is still too big after shrinking it. Try a closer, simpler shot.');
}

/** A "Take a photo" button for the phone: look at the picture first, say what it is, then keep it. Nothing is sent before you press the keep button. */
export function TakePhoto({
  itemType,
  itemRef,
  maxMb = 20,
  shipments = [],
}: {
  itemType: ItemType;
  itemRef: string;
  maxMb?: number;
  shipments?: { id: number; label: string }[];
}) {
  const t = useT();
  const client = useQueryClient();
  const input = useRef<HTMLInputElement>(null);
  const [working, setWorking] = useState(false);
  const [photo, setPhoto] = useState<{ blob: Blob; url: string } | null>(null);
  const [kind, setKind] = useState<(typeof KINDS)[number][0]>('crate-photo');
  const [saving, setSaving] = useState(false);
  // 0 means keep it with the job; a shipment id files a delivery paper or freight invoice to that shipment.
  const [toShipment, setToShipment] = useState(0);
  const canFile = (kind === 'delivery-paper' || kind === 'freight-invoice') && shipments.length > 0;

  useEffect(
    () => () => {
      if (photo) URL.revokeObjectURL(photo.url);
    },
    [photo],
  );

  async function picked(list: FileList | null) {
    const file = list?.[0];
    if (input.current) input.current.value = '';
    if (!file) return;
    setWorking(true);
    try {
      const blob = await toJpeg(file, Math.max(1, maxMb) * 1024 * 1024);
      setPhoto({ blob, url: URL.createObjectURL(blob) });
    } catch (e) {
      toast.error('That picture can’t be used', {
        description: e instanceof PhotoError ? e.message : 'It could not be read. Take it again.',
      });
    } finally {
      setWorking(false);
    }
  }
  async function keep() {
    if (!photo) return;
    setSaving(true);
    try {
      const stamp = new Date().toISOString().slice(0, 16).replace(/[-:T]/g, '');
      const file = new File([photo.blob], `${kind}-${stamp}.jpg`, { type: 'image/jpeg' });
      if (canFile && toShipment) {
        const form = new FormData();
        form.append('kind', kind === 'delivery-paper' ? 'pod' : 'freight_invoice');
        form.append('file', file, file.name);
        const res = await authFetch(`/api/v1/follow-ups/logistics/${toShipment}/file`, { method: 'POST', body: form });
        const out = (await res.json().catch(() => null)) as { detail?: unknown; next?: string } | null;
        if (!res.ok) throw new Error(typeof out?.detail === 'string' ? out.detail : `It was not filed (${res.status}).`);
        toast.success('Filed to the shipment', {
          description: out?.next && out.next !== 'done' ? `Next: ${out.next}` : 'Nothing more is missing.',
        });
        void client.invalidateQueries({ queryKey: ['follow-ups'] });
        setPhoto(null);
        return;
      }
      await uploadFiles(itemType, itemRef, [file]);
      toast.success('Photo added', { description: KINDS.find((k) => k[0] === kind)?.[1] });
      void client.invalidateQueries({ queryKey: ['files'] });
      setPhoto(null);
    } catch (e) {
      toast.error('The photo was not added', { description: e instanceof Error ? e.message : 'Try again.' });
    } finally {
      setSaving(false);
    }
  }

  return (
    <>
      <Button type="button" size="xs" variant="outline" disabled={working} onClick={() => input.current?.click()}>
        {working ? <Loader2 className="animate-spin" /> : <Camera />} {t('Take a photo')}
      </Button>
      <input
        ref={input}
        type="file"
        accept="image/*"
        capture="environment"
        className="sr-only"
        aria-label={t('Take a photo')}
        onChange={(e) => void picked(e.target.files)}
      />
      {photo && (
        <Dialog open onOpenChange={(o) => !o && !saving && setPhoto(null)}>
          <DialogContent className="sm:max-w-md">
            <DialogHeader>
              <DialogTitle>Use this photo?</DialogTitle>
              <DialogDescription>
                Check that it is clear and shows what you meant. It is only kept when you press “Use this photo”.
              </DialogDescription>
            </DialogHeader>
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={photo.url} alt="The photo you just took" className="max-h-72 w-full rounded-md border object-contain" />
            <Field label="What is it?">
              <select
                className="h-10 w-full rounded-md border bg-background px-2 text-sm"
                value={kind}
                onChange={(e) => setKind(e.target.value as typeof kind)}
              >
                {KINDS.map(([k, label]) => (
                  <option key={k} value={k}>
                    {label}
                  </option>
                ))}
              </select>
            </Field>
            {canFile && (
              <Field label="Where does it go?">
                <select
                  className="h-10 w-full rounded-md border bg-background px-2 text-sm"
                  value={toShipment}
                  onChange={(e) => setToShipment(Number(e.target.value))}
                >
                  <option value={0}>Keep it with this job</option>
                  {shipments.map((s) => (
                    <option key={s.id} value={s.id}>
                      File it to shipment {s.label}
                    </option>
                  ))}
                </select>
              </Field>
            )}
            <DialogFooter>
              <Button
                variant="ghost"
                disabled={saving}
                onClick={() => {
                  setPhoto(null);
                  input.current?.click();
                }}
              >
                Take it again
              </Button>
              <Button disabled={saving} onClick={() => void keep()}>
                {saving && <Loader2 className="animate-spin" />} Use this photo
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      )}
    </>
  );
}

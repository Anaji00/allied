/** True when the server said there is no address to send to (its flag, or its plain sentence about an email address). */
export function needsAddress(
  out: { needs_address?: boolean; drafted?: boolean } | null | undefined,
  ok: boolean,
  sentence: string,
): boolean {
  if (out?.needs_address) return true;
  if (!ok) return /email address|no customer address|no address/i.test(sentence);
  return out?.drafted === false && /address/i.test(sentence);
}

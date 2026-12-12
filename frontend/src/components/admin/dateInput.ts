/** ISO instant -> value for <input type="datetime-local"> in the user's timezone. */
export function toLocalInput(iso: string | null): string {
  if (!iso) return ''
  const d = new Date(iso)
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`
}

/** datetime-local value -> ISO instant with timezone (the backend requires one); empty -> null. */
export const fromLocalInput = (v: string): string | null => (v ? new Date(v).toISOString() : null)

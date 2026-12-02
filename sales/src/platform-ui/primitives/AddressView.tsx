import type { ReactNode } from 'react'

/** An address shown as its lines (name, attention, street, city / province /
 *  postal code, country, phone) and an optional note; a dash when empty. Visual only.
 *  `phone`: how the phone line is shown, in place of the text (e.g. a sensitive value with its eye). */
export function AddressView({ value, note, phone }: {
  value: Record<string, unknown> | null | undefined; note?: string; phone?: ReactNode
}) {
  const a = value ?? {}
  const s = (k: string) => (typeof a[k] === 'string' && (a[k] as string).trim() ? (a[k] as string).trim() : null)
  const lines = [
    s('name') ?? s('company'), s('attention') && `Attn: ${s('attention')}`, s('address1'), s('address2'),
    [s('city'), s('province') ?? s('province_code'), s('zip')].filter(Boolean).join(' ') || null,
    s('country') ?? s('country_code'), phone === undefined ? s('phone') : null,
  ].filter(Boolean) as string[]
  const phoneLine = phone !== undefined && s('phone') ? phone : null
  return (
    <span className="flex flex-col">
      {lines.length === 0 && !phoneLine ? <span className="text-neutral-500">—</span> : lines.map((l, i) => <span key={i}>{l}</span>)}
      {phoneLine && <span>{phoneLine}</span>}
      {note && <span className="text-xs text-neutral-500">{note}</span>}
    </span>
  )
}

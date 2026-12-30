import { useState, type ReactNode } from 'react'
import { Eye, EyeOff } from 'lucide-react'
import { IconButton } from '../primitives/IconButton'
import { Icon } from '../primitives/Icon'
import { useListMeta, type ListMeta } from '../resource/listMeta'

/** What a sensitive value is revealed through: a list's resource (its /meta says which paths are sensitive and whether
 *  this person may reveal them; `reveal` asks the server for one path's real value). */
export interface RevealSource {
  basePath: string
  meta: () => Promise<ListMeta>
  reveal: (id: number, field: string) => Promise<{ field: string; value: unknown }>
}

/** A personal value as the server answers it (masked), with an eye to show it whole — only for whom /meta says may
 *  reveal it. A press asks the server (it checks, and logs who looked at which field, never the value); the value stays
 *  shown until this view goes away, or the eye is pressed again. */
export function SensitiveValue({ source, id, path, label, value, render }: {
  source: RevealSource; id: number; path: string
  /** What is revealed, in words: "Show <label>". */
  label: string
  /** The masked value, as answered. */
  value: ReactNode
  /** How a revealed value is shown (default: as text). */
  render?: (value: unknown) => ReactNode
}) {
  const meta = useListMeta(source).data
  const revealable = !!meta?.sensitive?.find((s) => s.path === path)?.revealable
  const [shown, setShown] = useState<{ value: unknown } | null>(null)
  const [pending, setPending] = useState(false)
  const [failed, setFailed] = useState(false)
  if (value == null || value === '') return <>{value ?? null}</>
  const show = async () => {
    setPending(true)
    setFailed(false)
    try {
      setShown({ value: (await source.reveal(id, path)).value })
    } catch {
      setFailed(true)
    } finally {
      setPending(false)
    }
  }
  const whole = shown ? (render ? render(shown.value) : String(shown.value ?? '')) : value
  return (
    <span className="inline-flex min-w-0 items-start gap-1" data-sensitive={path}>
      <span className="min-w-0">{whole}</span>
      {revealable && (
        <IconButton label={shown ? `Hide ${label}` : `Show ${label}`} pending={pending} className="h-5 w-5 flex-none"
          icon={<Icon icon={shown ? EyeOff : Eye} />} onClick={() => (shown ? setShown(null) : void show())} />
      )}
      {failed && <span role="alert" className="text-xs text-danger-700">Couldn&apos;t show it</span>}
    </span>
  )
}

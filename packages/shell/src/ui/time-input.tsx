import React from 'react'
import { Input, type InputProps } from './input'

// A time of day typed on the 24-hour clock (UI-DATE-002, ISS-0448): always
// "HH:MM", whatever language or region the browser is set to. The browser's
// <input type="time"> shows "09:00 AM" on an English (US) system, so every
// time field in UniOps uses this one (rules-guard UI-DATE-004).
//
//  - value / onChange carry "HH:MM" ('' when empty). A value with seconds
//    ("08:00:00", as some APIs send it) is shown as "08:00".
//  - Typing: digits only; four digits get the colon ("1530" → 15:30), three
//    stay as typed until the field is left ("930" → 09:30), so typing 9-3-0
//    key by key never turns into "93:0".
//    On leaving the field a short entry is completed: "9" → 09:00,
//    "930" → 09:30, "9:5" → 09:05. Something that is not a time goes back to
//    the last good value.
//  - ArrowUp / ArrowDown step the hour (cursor in the hour) or the minutes
//    (cursor in the minutes) by `minuteStep`, wrapping around midnight.

const FULL = /^([01]\d|2[0-3]):([0-5]\d)$/
const pad2 = (n: number) => String(n).padStart(2, '0')

/** "HH:MM" of a value, or '' if it is not a time ("08:00:00" → "08:00"). */
function shown(value: string | null | undefined): string {
  const m = /^(\d{1,2}):(\d{2})/.exec(value ?? '')
  if (!m) return ''
  const h = Number(m[1]); const mi = Number(m[2])
  return h < 24 && mi < 60 ? `${pad2(h)}:${pad2(mi)}` : ''
}

/** Complete a typed entry: "9" → "09:00", "930" → "09:30", "9:5" → "09:05",
 *  "0930" → "09:30". null when it is not a time of day. Exported for tests. */
export function normalizeTime(raw: string): string | null {
  const s = raw.trim()
  if (!s) return ''
  let h: number; let m: number
  const parts = /^(\d{1,2}):(\d{0,2})$/.exec(s)
  if (parts) {
    h = Number(parts[1]); m = parts[2] ? Number(parts[2]) : 0
  } else if (/^\d{1,4}$/.test(s)) {
    if (s.length <= 2) { h = Number(s); m = 0 } else { h = Number(s.slice(0, s.length - 2)); m = Number(s.slice(-2)) }
  } else return null
  return h < 24 && m < 60 ? `${pad2(h)}:${pad2(m)}` : null
}

/** While typing: keep digits and one colon; four digits without a colon get
 *  one ("1530" → "15:30"). Three digits stay as they are ("930" is completed
 *  to 09:30 on blur): adding the colon after two digits made "93:0". */
function typing(raw: string): string {
  let s = raw.replace(/[^\d:]/g, '')
  const i = s.indexOf(':')
  if (i >= 0) s = s.slice(0, i + 1) + s.slice(i + 1).replace(/:/g, '')
  else if (s.length >= 4) s = `${s.slice(0, 2)}:${s.slice(2)}`
  return s.slice(0, 5)
}

export interface TimeInputProps
  extends Omit<InputProps, 'type' | 'value' | 'defaultValue' | 'onChange' | 'inputMode' | 'maxLength'> {
  /** "HH:MM" (24-hour) or ''. */
  value: string | null | undefined
  onChange: (value: string) => void
  /** Minutes ArrowUp / ArrowDown move in the minutes part. Default 1. */
  minuteStep?: number
}

export const TimeInput = React.forwardRef<HTMLInputElement, TimeInputProps>(
  ({ value, onChange, minuteStep = 1, onBlur, onFocus, onKeyDown, placeholder = 'HH:MM', ...props }, ref) => {
    const current = shown(value)
    const [draft, setDraft] = React.useState(current)
    const focused = React.useRef(false)
    // A new value from outside (form reset, data loaded) replaces what is shown,
    // unless the user is typing in the field.
    React.useEffect(() => { if (!focused.current) setDraft(current) }, [current])

    const commit = (text: string) => {
      setDraft(text)
      if (text !== current) onChange(text)
    }

    return (
      <Input
        ref={ref}
        type="text"
        inputMode="numeric"
        autoComplete="off"
        maxLength={5}
        placeholder={placeholder}
        value={draft}
        onFocus={(e) => { focused.current = true; onFocus?.(e) }}
        onChange={(e) => {
          const next = typing(e.target.value)
          setDraft(next)
          if (next === '') { if (current !== '') onChange('') }
          else if (FULL.test(next) && next !== current) onChange(next)
        }}
        onBlur={(e) => {
          focused.current = false
          const n = normalizeTime(draft)
          if (n === null) setDraft(current)
          else commit(n)
          onBlur?.(e)
        }}
        onKeyDown={(e) => {
          onKeyDown?.(e)
          if (e.defaultPrevented || (e.key !== 'ArrowUp' && e.key !== 'ArrowDown')) return
          e.preventDefault()
          const base = normalizeTime(draft) || current || '00:00'
          const [h, m] = base.split(':').map(Number)
          const dir = e.key === 'ArrowUp' ? 1 : -1
          const inHour = (e.currentTarget.selectionStart ?? 0) <= 2
          const total = ((inHour ? (h + dir) * 60 + m : h * 60 + m + dir * minuteStep) % 1440 + 1440) % 1440
          const text = `${pad2(Math.floor(total / 60))}:${pad2(total % 60)}`
          const el = e.currentTarget
          const pos = el.selectionStart
          commit(text)
          requestAnimationFrame(() => { if (pos != null) el.setSelectionRange(pos, pos) })
        }}
        {...props}
      />
    )
  },
)
TimeInput.displayName = 'TimeInput'

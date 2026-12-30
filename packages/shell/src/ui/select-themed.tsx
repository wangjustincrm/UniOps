/**
 * ISS-0432 step 1: the open list of a Select in the theme's own look (the
 * DropdownPortal + MenuItem of every Shell picker) instead of the browser's
 * grey list, in every app (ISS-0432 step 1 Portal, step 2 all apps).
 * <SelectLookProvider look="native"> keeps the browser's list where needed.
 *
 * The native <select> stays in the page, invisible: it holds the value, takes
 * the ref / name / required / form post, keeps the width the options give it,
 * and its onChange is what a pick fires. The button over it shows the chosen
 * option and opens the list. The options are read from the select itself, so
 * callers keep writing <option> / <optgroup> exactly as before.
 *
 * More than 10 options to choose from: a search box at the top of the list
 * (typing keeps only the options that contain the text; none: "No matches").
 * Keyboard: ArrowDown / ArrowUp / Enter / Space open; in the list the arrows
 * move (disabled rows are skipped, the ends wrap), Enter picks, Escape and Tab
 * close; without a search box a letter jumps to the next option starting with
 * it. Phones and tablets (coarse pointer) keep the native picker.
 */
import React, { useCallback, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { Check, ChevronDown, Search } from 'lucide-react'
import { cn } from '../lib/cn'
import { controlClass, selectWrapStyle } from './input'
import { DropdownPortal, useAnchorRect } from './popover'
import { MenuItem } from './choice'
import { scrollActiveIntoView } from './form-keys'
import type { SelectProps } from './controls'

/** More choices than this: the list gets a search box. */
export const SELECT_SEARCH_OVER = 10

interface Opt {
  /** Position in select.options (what a pick sets as selectedIndex). */
  index: number
  label: string
  disabled: boolean
  group?: string
}

function readOptions(sel: HTMLSelectElement): Opt[] {
  const out: Opt[] = []
  Array.from(sel.options).forEach((o, index) => {
    if (o.hidden) return
    const g = o.parentElement instanceof HTMLOptGroupElement ? o.parentElement : null
    out.push({ index, label: o.text, disabled: o.disabled || !!g?.disabled, group: g?.label || undefined })
  })
  return out
}

function Highlight({ text, q }: { text: string; q: string }) {
  const i = q ? text.toLowerCase().indexOf(q) : -1
  if (i < 0) return <>{text || ' '}</>
  return (
    <>
      {text.slice(0, i)}
      <span className="font-semibold text-accent-fg">{text.slice(i, i + q.length)}</span>
      {text.slice(i + q.length)}
    </>
  )
}

export const ThemedSelect = React.forwardRef<HTMLSelectElement, SelectProps>(function ThemedSelect(
  { className, error, warning, selectSize = 'md', narrow, children, disabled, title, onFocus, ...props }, ref,
) {
  const selectRef = useRef<HTMLSelectElement | null>(null)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const listRef = useRef<HTMLDivElement>(null)
  const [open, setOpen] = useState(false)
  const [opts, setOpts] = useState<Opt[]>([])
  const [query, setQuery] = useState('')
  /** Keyboard row: an index into `shown`, -1 = none. */
  const [kb, setKb] = useState(-1)
  const [shownValue, setShownValue] = useState({ label: '', index: -1, name: '' })
  const rect = useAnchorRect(open, triggerRef)

  const setRefs = useCallback((el: HTMLSelectElement | null) => {
    selectRef.current = el
    if (typeof ref === 'function') ref(el)
    else if (ref) ref.current = el
  }, [ref])

  // After every render the button shows what the select holds: a controlled
  // value, options that loaded late, a pick the caller refused.
  useLayoutEffect(() => {
    const sel = selectRef.current
    if (!sel) return
    const index = sel.selectedIndex
    const label = index >= 0 ? sel.options[index].text : ''
    const name = sel.labels?.[0]?.textContent?.trim() ?? ''
    if (label !== shownValue.label || index !== shownValue.index || name !== shownValue.name) {
      setShownValue({ label, index, name })
    }
  })

  const searchable = useMemo(() => opts.filter((o) => !o.disabled).length > SELECT_SEARCH_OVER, [opts])
  const q = query.trim().toLowerCase()
  const shown = useMemo(() => (q ? opts.filter((o) => o.label.toLowerCase().includes(q)) : opts), [opts, q])

  // Keep the keyboard row (at first the chosen option) in view.
  useLayoutEffect(() => {
    if (open) scrollActiveIntoView(listRef.current)
  }, [open, kb, rect !== null]) // eslint-disable-line react-hooks/exhaustive-deps

  const openList = () => {
    const sel = selectRef.current
    if (!sel || disabled) return
    const list = readOptions(sel)
    setOpts(list)
    setQuery('')
    setKb(list.findIndex((o) => o.index === sel.selectedIndex && !o.disabled))
    setOpen(true)
  }
  const close = (focusButton = true) => {
    setOpen(false)
    setKb(-1)
    if (focusButton) triggerRef.current?.focus()
  }
  const pick = (o: Opt | undefined) => {
    const sel = selectRef.current
    if (!o || o.disabled || !sel) return
    if (sel.selectedIndex !== o.index) {
      sel.selectedIndex = o.index
      // The caller's onChange (React listens for the native change event).
      sel.dispatchEvent(new Event('change', { bubbles: true }))
    }
    close()
  }
  const move = (step: 1 | -1) => {
    const n = shown.length
    let i = kb < 0 ? (step > 0 ? -1 : 0) : kb
    for (let t = 0; t < n; t++) {
      i = (i + step + n) % n
      if (!shown[i].disabled) { setKb(i); return }
    }
  }
  const onKey = (e: React.KeyboardEvent<HTMLElement>) => {
    if (e.nativeEvent.isComposing) return
    if (!open) {
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp' || e.key === 'Enter' || e.key === ' ') {
        e.preventDefault()
        openList()
      }
      return
    }
    if (e.key === 'ArrowDown') { e.preventDefault(); move(1) }
    else if (e.key === 'ArrowUp') { e.preventDefault(); move(-1) }
    else if (e.key === 'Enter' || (e.key === ' ' && !searchable)) {
      e.preventDefault()
      if (kb < 0) close()
      else pick(shown[kb])
    } else if (e.key === 'Escape') {
      // Only the list closes, not a dialog the select sits in.
      e.preventDefault()
      e.stopPropagation()
      close()
    } else if (e.key === 'Tab') close(false)
    else if (searchable && e.key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey) {
      // Typed right after the click, before the search box is there to take
      // focus: the letters go into the search, not lost on the button.
      e.preventDefault()
      onSearch(query + e.key)
    } else if (!searchable && e.key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey) {
      const k = e.key.toLowerCase()
      for (let t = 1; t <= shown.length; t++) {
        const i = (kb + t + shown.length) % shown.length
        if (!shown[i].disabled && shown[i].label.toLowerCase().startsWith(k)) { setKb(i); return }
      }
    }
  }
  const onSearch = (text: string) => {
    setQuery(text)
    const t = text.trim().toLowerCase()
    const next = t ? opts.filter((o) => o.label.toLowerCase().includes(t)) : opts
    setKb(next.findIndex((o) => !o.disabled))
  }

  const rows: React.ReactNode[] = []
  let lastGroup: string | undefined
  shown.forEach((o, i) => {
    if (o.group && o.group !== lastGroup) {
      rows.push(
        <div key={`g${o.index}`} role="presentation"
          className="px-3 pb-1 pt-2 text-xs font-semibold uppercase tracking-wide text-fg-muted">
          {o.group}
        </div>,
      )
    }
    lastGroup = o.group
    const chosen = o.index === shownValue.index
    rows.push(
      <MenuItem
        key={o.index}
        role="option"
        aria-selected={chosen}
        disabled={o.disabled}
        data-active={i === kb || undefined}
        onClick={() => pick(o)}
        className={cn(
          o.group && 'pl-5',
          i === kb && 'bg-surface-subtle',
          chosen && 'bg-accent-soft font-medium text-accent-fg hover:bg-accent-soft focus-visible:bg-accent-soft',
        )}
      >
        <span className="min-w-0 flex-1 break-words"><Highlight text={o.label} q={q} /></span>
        {chosen && <Check aria-hidden className="h-4 w-4 shrink-0 text-accent" />}
      </MenuItem>,
    )
  })

  return (
    <div className={cn('relative inline-block align-middle', className)} style={selectWrapStyle(narrow)}>
      <select
        ref={setRefs}
        aria-hidden
        tabIndex={-1}
        disabled={disabled}
        className={cn(controlClass(error, selectSize, warning), 'pointer-events-none appearance-none pr-8 opacity-0')}
        {...props}
        // A label click or a form's focus() lands on the select: hand it to the button.
        onFocus={(e) => { onFocus?.(e); triggerRef.current?.focus() }}
      >
        {children}
      </select>
      <button
        ref={triggerRef}
        type="button"
        disabled={disabled}
        title={title}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-invalid={error || undefined}
        aria-label={props['aria-label'] ?? (shownValue.name || undefined)}
        onClick={() => (open ? close() : openList())}
        onKeyDown={onKey}
        className={cn(controlClass(error, selectSize, warning), 'absolute inset-0 truncate pr-8 text-left')}
      >
        {shownValue.label}
      </button>
      <ChevronDown aria-hidden className="pointer-events-none absolute right-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-fg-faint" />
      {open && rect && (
        <DropdownPortal
          anchorRect={rect}
          onClose={() => close()}
          width={Math.max(rect.width, 160)}
          flipHeight={Math.min(256, Math.max(shown.length, 1) * 36) + (searchable ? 49 : 0) + 10}
          className="max-h-none overflow-visible py-0"
        >
          {searchable && (
            <div className="border-b border-line p-2">
              <div className="relative">
                <Search aria-hidden className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-fg-faint" />
                <input
                  autoFocus
                  type="text"
                  value={query}
                  placeholder="Search…"
                  aria-label="Search options"
                  // Typing a search is not an edit of the form: the tab's
                  // unsaved mark (TabPane) skips it. A pick still counts.
                  data-unsaved-ignore=""
                  onChange={(e) => onSearch(e.target.value)}
                  onKeyDown={onKey}
                  className={cn(controlClass(false, 'sm'), 'pl-8')}
                />
              </div>
            </div>
          )}
          <div ref={listRef} role="listbox" className="max-h-64 overflow-y-auto py-1">
            {rows.length > 0 ? rows : <div className="px-3 py-2 text-sm text-fg-muted">No matches</div>}
          </div>
        </DropdownPortal>
      )}
    </div>
  )
})

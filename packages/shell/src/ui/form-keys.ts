/**
 * Enter in forms (ISS-0336).
 *
 * In a <form>, the browser turns Enter in a one-line field into a click on the
 * form's first submit button ("implicit submission"). Shell <Button>s have no
 * default type, so that first button can be Cancel, Save Draft or Book Room:
 * typing a name in a search field and pressing Enter left the page, saved a
 * draft or booked a room.
 *
 * Rule for every UniOps module:
 *   - In a document or settings form, Enter in a one-line field never submits.
 *     Only a click on the form's own button does.
 *   - A search picker handles Enter itself: it picks the highlighted match
 *     (usePickerKeys below).
 *   - Textareas keep Enter for a new line.
 *   - A form that SHOULD submit on Enter says so: role="search" for a search or
 *     filter box, data-enter-submits for a sign-in form, a scanner field or a
 *     chat box.
 *
 * The guard is installed once when the Shell is imported, so a new module gets
 * it without doing anything.
 */
import React, { useEffect, useRef, useState } from 'react'

/** Input types where Enter means "press this control", not "submit the form". */
const PRESS_TYPES = new Set(['button', 'submit', 'reset', 'image', 'file'])

/** True if this form keeps the browser's Enter-submits behaviour. */
export function enterSubmitsForm(form: HTMLFormElement): boolean {
  return form.matches('[role="search"], [data-enter-submits]')
}

/** Stop implicit submission for one keydown, if the rule above says so. */
export function blockFormEnter(e: KeyboardEvent): void {
  if (e.key !== 'Enter' || e.defaultPrevented || e.isComposing) return
  const t = e.target
  if (!(t instanceof HTMLInputElement) || PRESS_TYPES.has(t.type)) return
  const form = t.form
  if (!form || enterSubmitsForm(form)) return
  e.preventDefault()
}

let installedOn: Document | null = null

/** Install the guard on a document (idempotent). Capture phase, so a field's own
 *  handler that stops the event cannot let the browser submit the form; the
 *  field's handlers still run (a picker still picks on Enter). */
export function installFormEnterGuard(doc: Document | undefined = typeof document === 'undefined' ? undefined : document): void {
  if (!doc || installedOn === doc) return
  doc.addEventListener('keydown', blockFormEnter, true)
  installedOn = doc
}

export interface PickerKeys {
  /** Index of the highlighted match (give it to MenuItem active={i === active}). */
  active: number
  setActive: (i: number) => void
  /** Put on the picker's search <Input>. */
  onKeyDown: (e: React.KeyboardEvent<HTMLElement>) => void
  /** Put on the same <Input>: a click opens the list again after Enter or
   *  Escape closed it while the field kept focus (onFocus does not fire then). */
  onClick: () => void
  /** Put on the element that scrolls the match list (DropdownPortal panelRef,
   *  or the list box itself): the arrows keep the highlighted row in view. */
  listRef: React.RefObject<HTMLElement | null>
}

export interface PickerKeysOptions {
  /** The match list is showing and up to date (not while a search is loading). */
  open?: boolean
  /** Close the list (Escape; Enter with nothing highlighted). */
  onClose?: () => void
  /** Open the list again (a click in the field, or ArrowDown, while it is closed).
   *  Do what the field's onFocus does. */
  onOpen?: () => void
  /** Nothing is highlighted until the user moves with the arrows, so Enter alone
   *  never picks. For a field that may also keep free text (a receipt's vendor
   *  name): there, picking the first match by itself could bind the wrong one. */
  arrowsFirst?: boolean
}

/**
 * Keyboard for a search picker: ArrowDown / ArrowUp move the highlight (the
 * list scrolls to keep it in view), Enter picks the highlighted match (the first
 * one until the user moves, unless arrowsFirst), Escape closes. With nothing to
 * pick, Enter does nothing. While the list is closed, a click in the field or
 * ArrowDown opens it again (onOpen).
 *
 *   const keys = usePickerKeys(results, pick, { open, onOpen: () => setOpen(true), onClose: () => setOpen(false) })
 *   <Input onKeyDown={keys.onKeyDown} onClick={keys.onClick} … />
 *   <DropdownPortal panelRef={keys.listRef} …>
 *     {results.map((r, i) => <MenuItem active={i === keys.active} onClick={() => pick(r)} …/>)}
 */
export function usePickerKeys<T>(
  items: readonly T[],
  onPick: (item: T) => void,
  opts: PickerKeysOptions = {},
): PickerKeys {
  const start = opts.arrowsFirst ? -1 : 0
  const [raw, setActive] = useState(start)
  const open = opts.open ?? true
  // A new match list (the user typed on), or the list opening or closing,
  // starts from the top again, so Enter never picks a row because of where the
  // highlight was before (arrows, Escape, then a click to open it again).
  useEffect(() => { setActive(start) }, [items.length, items[0], start, open])
  const active = items.length === 0 ? -1 : Math.min(raw, items.length - 1)
  const listRef = useRef<HTMLElement | null>(null)
  // Set by an arrow key only, so a list that opens or reloads never scrolls by itself.
  const moved = useRef(false)
  useEffect(() => {
    if (!moved.current) return
    moved.current = false
    scrollActiveIntoView(listRef.current)
  }, [active])
  const move = (to: number) => { moved.current = to !== active; setActive(to) }
  const onKeyDown = (e: React.KeyboardEvent<HTMLElement>) => {
    if (e.nativeEvent.isComposing) return
    if (e.key === 'Escape') {
      // Only the list closes, not a dialog the picker sits in (as the Shell
      // Select does, ISS-0455 A).
      if (open && opts.onClose) { e.preventDefault(); e.stopPropagation(); opts.onClose() }
      return
    }
    if (!open && e.key === 'ArrowDown' && opts.onOpen) {
      e.preventDefault()
      opts.onOpen()
      return
    }
    if (!open || items.length === 0) {
      if (e.key === 'Enter') e.preventDefault()
      return
    }
    if (e.key === 'ArrowDown') { e.preventDefault(); move(Math.min(active + 1, items.length - 1)) }
    else if (e.key === 'ArrowUp') { e.preventDefault(); move(Math.max(active - 1, 0)) }
    else if (e.key === 'Enter') {
      e.preventDefault()
      if (active < 0) { opts.onClose?.(); return }
      onPick(items[active])
      setActive(start)
    }
  }
  const onClick = () => { if (!open) opts.onOpen?.() }
  return { active, setActive, onKeyDown, onClick, listRef }
}

/** Scroll the list box (only it, never the page) so its highlighted row
 *  (MenuItem active → data-active) is fully visible. */
export function scrollActiveIntoView(list: HTMLElement | null): void {
  const row = list?.querySelector<HTMLElement>('[data-active]')
  if (!list || !row) return
  const r = row.getBoundingClientRect()
  const b = list.getBoundingClientRect()
  if (r.top < b.top) list.scrollTop -= b.top - r.top
  else if (r.bottom > b.bottom) list.scrollTop += r.bottom - b.bottom
}

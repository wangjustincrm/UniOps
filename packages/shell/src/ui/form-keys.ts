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
import React, { useEffect, useState } from 'react'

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
}

export interface PickerKeysOptions {
  /** The match list is showing and up to date (not while a search is loading). */
  open?: boolean
  /** Close the list (Escape; Enter with nothing highlighted). */
  onClose?: () => void
  /** Nothing is highlighted until the user moves with the arrows, so Enter alone
   *  never picks. For a field that may also keep free text (a receipt's vendor
   *  name): there, picking the first match by itself could bind the wrong one. */
  arrowsFirst?: boolean
}

/**
 * Keyboard for a search picker: ArrowDown / ArrowUp move the highlight, Enter
 * picks the highlighted match (the first one until the user moves, unless
 * arrowsFirst), Escape closes. With nothing to pick, Enter does nothing.
 *
 *   const keys = usePickerKeys(results, pick, { open, onClose: () => setOpen(false) })
 *   <Input onKeyDown={keys.onKeyDown} … />
 *   {results.map((r, i) => <MenuItem active={i === keys.active} onClick={() => pick(r)} …/>)}
 */
export function usePickerKeys<T>(
  items: readonly T[],
  onPick: (item: T) => void,
  opts: PickerKeysOptions = {},
): PickerKeys {
  const start = opts.arrowsFirst ? -1 : 0
  const [raw, setActive] = useState(start)
  // A new match list (the user typed on) starts from the top again, so Enter
  // never picks a row because of where the highlight was in the old list.
  useEffect(() => { setActive(start) }, [items.length, items[0], start])
  const active = items.length === 0 ? -1 : Math.min(raw, items.length - 1)
  const open = opts.open ?? true
  const onKeyDown = (e: React.KeyboardEvent<HTMLElement>) => {
    if (e.nativeEvent.isComposing) return
    if (e.key === 'Escape') {
      if (open && opts.onClose) { e.preventDefault(); opts.onClose() }
      return
    }
    if (!open || items.length === 0) {
      if (e.key === 'Enter') e.preventDefault()
      return
    }
    if (e.key === 'ArrowDown') { e.preventDefault(); setActive(Math.min(active + 1, items.length - 1)) }
    else if (e.key === 'ArrowUp') { e.preventDefault(); setActive(Math.max(active - 1, 0)) }
    else if (e.key === 'Enter') {
      e.preventDefault()
      if (active < 0) { opts.onClose?.(); return }
      onPick(items[active])
      setActive(start)
    }
  }
  return { active, setActive, onKeyDown }
}

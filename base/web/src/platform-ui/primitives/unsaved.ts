import { createContext, createElement, useContext, useEffect, useRef, useState, type ReactNode } from 'react'
import { askOr } from './ask'

/** Forms with changes not saved yet, per place that can drop them (2026-11-10). A sheet, a dialog,
 *  a record sheet's tab and a list's open record each own a scope: leaving one asks only about the
 *  forms inside it (and in scopes nested inside it), never about a form behind it. A form reports
 *  itself to its nearest scope and every scope around it. */
export interface UnsavedScope {
  readonly own: Set<symbol>
  readonly parent: UnsavedScope | null
}

const ROOT: UnsavedScope = { own: new Set(), parent: null }
const Scope = createContext<UnsavedScope>(ROOT)

/** A new scope inside the current one (or inside `parent`); hand it to <UnsavedBoundary> and to confirmDiscard. */
export function useUnsavedScope(parent?: UnsavedScope): UnsavedScope {
  const around = useContext(Scope)
  const [scope] = useState<UnsavedScope>(() => ({ own: new Set(), parent: parent ?? around }))
  return scope
}

/** The scope a component is in (what leaving from here would drop). */
export const useCurrentUnsavedScope = (): UnsavedScope => useContext(Scope)

/** The forms below report to `scope`. */
export function UnsavedBoundary({ scope, children }: { scope: UnsavedScope; children?: ReactNode }) {
  return createElement(Scope.Provider, { value: scope }, children)
}

/** Each unsaved form's own save, when it has one: true once saved. */
const saves = new Map<symbol, { current: (() => Promise<boolean>) | undefined }>()

/** `save`: the form can save itself, so leaving may offer "Save and …" (when it is the only unsaved form there). */
export function useReportUnsaved(isDirty: boolean, save?: () => Promise<boolean>): void {
  const scope = useContext(Scope)
  const latest = useRef(save)
  useEffect(() => { latest.current = save })
  useEffect(() => {
    if (!isDirty) return undefined
    const id = Symbol('unsaved')
    const chain: UnsavedScope[] = []
    for (let s: UnsavedScope | null = scope; s; s = s.parent) chain.push(s)
    chain.forEach((s) => s.own.add(id))
    saves.set(id, latest)
    changed()
    return () => { chain.forEach((s) => s.own.delete(id)); saves.delete(id); changed() }
  }, [isDirty, scope])
}

/** Told each time a form becomes unsaved or stops being so (anywhere): an app tab says whether it holds unsaved input. */
const listeners = new Set<() => void>()
const changed = () => listeners.forEach((l) => l())
export function onUnsavedChange(listener: () => void): () => void {
  listeners.add(listener)
  return () => { listeners.delete(listener) }
}

/** True when nothing inside `scope` is lost by leaving it: nothing unsaved, or the person agreed to
 *  drop it (in the app's dialog). Leaving then unmounts those forms, which removes them. Without a
 *  scope: the whole app. */
export async function confirmDiscard(scope: UnsavedScope = ROOT, saveLabel?: string): Promise<boolean> {
  if (scope.own.size === 0) return true
  const save = scope.own.size === 1 && saveLabel ? saves.get([...scope.own][0])?.current : undefined
  const a = await askOr({ title: 'Discard your changes?', description: 'You have changes that are not saved.',
    confirmLabel: 'Discard', cancelLabel: 'Keep editing', destructive: true, alsoLabel: save && saveLabel })
  return a === 'also' ? save!() : a
}

/** Runs `leave` once nothing inside `scope` would be lost: at once when nothing is unsaved (no
 *  flicker, same tick), else after the person agrees — or, with `saveLabel` ("Save and try"), once the one unsaved
 *  form that can save itself has saved. */
export function whenDiscarded(scope: UnsavedScope, leave: () => void, saveLabel?: string): void {
  if (scope.own.size === 0) { leave(); return }
  // Asked already (the focus coming back to the tab that was chosen asks again while its save runs): one question.
  if (asking.has(scope)) return
  asking.add(scope)
  void confirmDiscard(scope, saveLabel).then((ok) => { if (ok) leave() }).finally(() => asking.delete(scope))
}
const asking = new WeakSet<UnsavedScope>()

/** Whether anything inside `scope` is unsaved (a test, or a "Saved" indicator). */
export const hasUnsaved = (scope: UnsavedScope = ROOT) => scope.own.size > 0

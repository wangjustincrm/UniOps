import { useCallback, useEffect, useRef, useState } from 'react'
import type { WithheldSince } from './withheldChange'

/** An edit of a versioned record (2026-11-10): the version is the one the person started from, and
 *  a save sends it, so the server refuses (entity.stale) instead of writing over someone else's
 *  change. When the record changes meanwhile: nothing typed yet → the form takes the new values;
 *  something typed → it is kept, and either the new version is taken around it (it changed nothing this form edits) or
 *  ChangedElsewhere names what changed and offers Reload. Never a silent remount. */
/** The version an edit started from, to send with its save. A form that edits a record is given its version (`version`):
 *  never the record's latest, whose content the person has not seen. */
export function versionOf(edit: { version: number | undefined }): number {
  if (edit.version === undefined) throw new Error('a form that edits a record needs its version')
  return edit.version
}

/** Which of these a newer record brought (by name), for ChangedElsewhere: the form's own labels. */
export function whatChanged(parts: { label: string; before: unknown; now: unknown }[]): string[] {
  const text = (v: unknown) => JSON.stringify(v ?? '')
  return parts.filter((p) => text(p.before) !== text(p.now)).map((p) => p.label)
}

/** The form's side of it: what differs, and what to load. */
export interface EditVersionForm {
  /** The labels of the fields this form edits (not its read-only ones) that the newer record brought another value for. */
  editedChanged: () => string[]
  /** Whether something kept from this person may have changed too (withheldChange.ts). Not given: not known, so a newer
   *  version is never taken over typed input. */
  withheldSince?: WithheldSince
  /** Loads the record as it is now: with `keepTyped`, everything but what was typed. */
  reload: (keepTyped: boolean) => void
}

/** Typed input and a newer version: where that version changed none of the fields the form edits, and surely nothing kept
 *  from the person, the form takes it by itself and keeps what was typed, so Save works (it sends the version the form
 *  now stands on: the server's check is as before). Else the person is told and decides. */
export function useEditVersion(current: number | undefined, dirty: boolean, form: EditVersionForm) {
  const [stands, setStands] = useState({ seen: current, keepTyped: false })
  const seen = stands.seen
  // A version only grows: a lower one is the page's record not yet read again after this form's own save (adopt).
  const changed = current !== undefined && seen !== undefined && current > seen
  const formRef = useRef(form)
  useEffect(() => { formRef.current = form })
  // What is kept from the person is asked once per pair of versions, and only when nothing they edit differs.
  const pair = `${seen}>${current}`
  const [answer, setAnswer] = useState<{ pair: string; same: boolean } | null>(null)
  const untouched = changed && dirty && !!form.withheldSince && form.editedChanged().length === 0
  useEffect(() => {
    const ask = formRef.current.withheldSince
    if (!untouched || !ask) return
    let live = true
    const say = (same: boolean) => { if (live) setAnswer({ pair, same }) }
    ask(seen!, current!).then((kept) => say(!kept), () => say(false))
    return () => { live = false }
  }, [untouched, pair, seen, current])
  const known = answer?.pair === pair ? answer : null
  const quiet = untouched && known?.same === true
  // Nothing typed, or nothing of it touched: take the new version at once (state adjusted while rendering, React's
  // pattern for a value that follows a prop); the effect below then loads its values into the form.
  if (changed && (!dirty || quiet)) setStands({ seen: current, keepTyped: dirty })
  const started = useRef(seen)
  useEffect(() => {
    if (stands.seen === started.current) return
    started.current = stands.seen
    formRef.current.reload(stands.keepTyped)
  }, [stands])
  const takeTheirs = useCallback(() => setStands({ seen: current, keepTyped: false }), [current])
  // Our own save: the version it made is the one the form now stands on (no reload: it shows
  // what was saved), so a second save is never sent with the version before it.
  const adopt = useCallback((v: number) => { started.current = v; setStands({ seen: v, keepTyped: false }) }, [])
  return {
    /** The version to send with the save. */
    seen,
    /** Typed input, and a newer version that is not taken by itself (not while that is still being asked). */
    changedElsewhere: changed && dirty && !quiet && !(untouched && !known),
    takeTheirs,
    adopt,
  }
}

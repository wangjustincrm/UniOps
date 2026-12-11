// F5 the lines of a document in its form: add, change and remove lines; every document with lines uses this one.
// The form owns the drafts and sends them with the document (`./lines.ts`); this part only draws and edits them.
import { useEffect, useRef, useState } from 'react'

import { useT } from '../i18n/messages'
import { Button, TextField } from '../ui'
import { newLine, type LineDraft, type LineErrors, type LinesDef } from './lines'

export interface LinesEditorProps {
  readonly def: LinesDef
  readonly mode: 'create' | 'update'
  readonly lines: readonly LineDraft[]
  readonly errors: LineErrors
  readonly onChange: (lines: LineDraft[], errors: LineErrors) => void
  /** Filled by the editor: puts the cursor on a line's field (used when a save comes back with a line error). */
  readonly focusRef: { current: ((key: string, field: string) => void) | null }
}

export function LinesEditor({ def, mode, lines, errors, onChange, focusRef }: LinesEditorProps) {
  const t = useT()
  const inputs = useRef(new Map<string, HTMLInputElement>())
  const addButton = useRef<HTMLButtonElement>(null)
  const [focusNext, setFocusNext] = useState<string | null>(null)
  focusRef.current = (key, field) => inputs.current.get(`${key}/${field}`)?.focus()
  useEffect(() => {
    if (focusNext) {
      inputs.current.get(`${focusNext}/${def.fields[0]}`)?.focus()
      setFocusNext(null)
    }
  }, [focusNext, def.fields])

  const limitsOf = (line: LineDraft) => (line.saved ? def.part.inputs.update : def.part.inputs.create) ?? {}
  const setValue = (line: LineDraft, name: string, value: string) => {
    const { [name]: _dropped, ...rest } = errors[line.key] ?? {}
    onChange(lines.map((l) => (l === line ? { ...l, values: { ...l.values, [name]: value } } : l)),
      { ...errors, [line.key]: rest })
  }
  const remove = (line: LineDraft) => {
    const { [line.key]: _dropped, ...rest } = errors
    onChange(lines.filter((l) => l !== line), rest)
    addButton.current?.focus()
  }
  const add = () => {
    const line = newLine(def)
    onChange([...lines, line], errors)
    setFocusNext(line.key)
  }

  return (
    <fieldset className="lines">
      <legend>{t(def.part.labelPlural)}</legend>
      {lines.length === 0 ? <p className="lines-empty">{t('platform.lines.empty')}</p> : null}
      <ol className="lines-list">
        {lines.map((line, i) => {
          const name = t('platform.lines.line', { n: i + 1 })
          return (
            <li key={line.key} className="line" aria-label={name}>
              <span className="line-no" aria-hidden="true">{i + 1}</span>
              {def.fields.map((field) => {
                const meta = def.part.fields[field]
                const lim = limitsOf(line)[field]
                return (
                  <TextField key={field} name={`lines.${line.key}.${field}`} label={t(meta.labelKey)}
                    value={line.values[field]} onChange={(v) => setValue(line, field, v)} error={errors[line.key]?.[field]}
                    isRequired={Boolean(lim?.required) || !meta.nullable} maxLength={lim?.maxLength}
                    inputRef={(el: HTMLInputElement | null) => {
                      if (el) inputs.current.set(`${line.key}/${field}`, el)
                      else inputs.current.delete(`${line.key}/${field}`)
                    }} />
                )
              })}
              <Button variant="secondary" aria-label={t('platform.lines.remove_named', { line: name })}
                onPress={() => remove(line)}>{t('platform.lines.remove')}</Button>
            </li>
          )
        })}
      </ol>
      {mode === 'create' || def.part.inputs.create ? (
        <Button variant="secondary" ref={addButton} onPress={add}>{t('platform.lines.add')}</Button>
      ) : null}
    </fieldset>
  )
}

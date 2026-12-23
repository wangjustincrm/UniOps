import * as RP from '@radix-ui/react-popover'
import { useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { Select } from '../primitives/Select'
import { Checkbox } from '../primitives/Checkbox'
import { submitOnEnter } from '../primitives/submitOnEnter'
import { Button } from '../primitives/shell'
import { Hint } from '../primitives/Text'
import type { FieldMeta } from '../resource/listMeta'
import type { Filter } from '../resource/querySpec'
import type { MarkDef } from '../primitives/Mark'
import { opLabel, panelOps } from './listView'
import { cleared, draftFrom, filterFrom, type Draft, type DraftOp } from './searchDraft'
import { ValueInput } from './ValueInput'
import { TourMark } from '../help'

export interface FieldSearchProps {
  /** The field searched (the first shown, with `choices`). */
  field: FieldMeta
  /** A column drawn from several fields: the ones it searches, a picker at the top (each its own search). */
  choices?: FieldMeta[]
  /** With `choices`: a field's current filters (what it starts from when picked). */
  filtersOf?: (name: string) => Filter[]
  /** Its name and heading (default the field's label): the column's, when it has choices. */
  title?: string
  /** That field's current filters (what the popover starts from). */
  filters: Filter[]
  open: boolean
  onOpenChange: (open: boolean) => void
  /** The field's search as it now is: none (cleared) or one filter; replaces that field's filters (`field`: which one). */
  onApply: (filters: Filter[], field: string) => void
  /** "All fields…": the whole search panel, this field in it. */
  onAllFields?: () => void
  suggest?: (field: string, query: string) => Promise<string[]>
  /** Where it opens and where focus goes back on close: a column header's control, a Search chip. */
  children: ReactNode
  /** The column's marks (column meta `marks`): each a choice of its own, on or off at once, beside the field's search. */
  marks?: { def: MarkDef; on: boolean }[]
  onMark?: (def: MarkDef, on: boolean) => void
}

/** One field's search, at its column or its chip (#32 a / c): only that field's operator and values; Search applies it,
 *  Clear empties it (Search then removes it), All fields… opens the panel. Escape closes; focus goes back to where it opened. */
export function FieldSearch({ field, choices, filtersOf, title, filters, open, onOpenChange, onApply, onAllFields, suggest, children, marks, onMark }: FieldSearchProps) {
  const [picked, setPicked] = useState<string | null>(null)  // with choices: the field being searched now
  const current = (choices && picked ? choices.find((c) => c.name === picked) : undefined) ?? field
  const name = title ?? field.label
  const anchor = useRef<HTMLSpanElement>(null)
  const opener = useRef<HTMLElement | null>(null)  // what opened it (the header's icon, the column menu): focus goes back there
  // Before the popover takes the focus (a layout effect runs ahead of its own): what had it, opened it.
  useLayoutEffect(() => { if (open) opener.current = document.activeElement as HTMLElement | null }, [open])
  const elsewhere = useRef(false)  // closed for the whole panel: focus goes there, not back here
  return (
    <RP.Root open={open} onOpenChange={onOpenChange}>
      <RP.Anchor asChild><span ref={anchor} className="inline-flex items-center">{children}</span></RP.Anchor>
      <RP.Portal>
        <RP.Content align="start" sideOffset={6} aria-label={`Search ${name}`} role="dialog"
          onCloseAutoFocus={(e) => {
            e.preventDefault()
            // Back to what opened it (a header's filter icon, beside or in its anchor); gone (a menu's item): the anchor's button.
            const o = opener.current
            const back = o?.isConnected && o !== document.body ? o
              : anchor.current?.querySelector<HTMLElement>('[aria-haspopup="menu"]') ?? anchor.current?.querySelector<HTMLElement>('button')  // the column menu
            if (!elsewhere.current) back?.focus()
            opener.current = null
            elsewhere.current = false
          }}
          className="z-50 flex w-80 max-w-[calc(100vw-2rem)] flex-col gap-2 rounded-lg border border-neutral-200 bg-white p-3 shadow-lg focus:outline-none">
          {open && <FieldSearchForm key={current.name} field={current} filters={current === field ? filters : (filtersOf?.(current.name) ?? [])}
            suggest={suggest} heading={name}
            picker={choices && choices.length > 1 && (
              // A column drawn from several fields: which one to search (each its own search, its chip its own name).
              <Select aria-label={`${name}: which field`} value={current.name}
                onChange={(v) => setPicked(v ?? field.name)}
                options={choices.map((c) => ({ value: c.name, label: c.label }))} />
            )}
            onAllFields={onAllFields && (() => { elsewhere.current = true; onAllFields() })}
            onApply={(next) => { onApply(next, current.name); onOpenChange(false) }} />}
          {open && marks && marks.length > 0 && onMark && (
            <fieldset data-column-marks className="flex flex-col gap-1 border-t border-neutral-100 pt-2">
              <legend className="mb-1 text-xs font-medium uppercase tracking-wide text-neutral-600">Marks</legend>
              {marks.map(({ def, on }) => (
                <Checkbox key={def.label} checked={on} onCheckedChange={(c) => onMark(def, c)} label={def.label} />
              ))}
            </fieldset>
          )}
        </RP.Content>
      </RP.Portal>
    </RP.Root>
  )
}

function FieldSearchForm({ field, filters, onApply, onAllFields, suggest, heading, picker }: Pick<FieldSearchProps, 'field' | 'filters' | 'onAllFields' | 'suggest'>
  & { onApply: (filters: Filter[]) => void; heading: string; picker?: ReactNode }) {
  const [d, setD] = useState<Draft>(() => ({ ...draftFrom(field, filters), on: true }))
  const set = (p: Partial<Draft>) => setD((x) => ({ ...x, ...p }))
  const ops = panelOps(field)
  const apply = () => { const f = filterFrom(field, d); onApply(f ? [f] : []) }
  return (
    <form className="flex flex-col gap-2" onKeyDownCapture={submitOnEnter} onSubmit={(e) => { e.preventDefault(); apply() }}>
      <TourMark help="list.columnSearch" slot="list.columnSearch"><h3 className="text-sm font-semibold text-neutral-800">{heading}</h3></TourMark>
      {picker}
      {ops.length > 1 && (
        <Select aria-label={`${field.label}: how to compare`} value={d.op}
          onChange={(op) => set({ op: (op ?? ops[0]) as DraftOp, ...(op === 'within' || d.op === 'within' ? { values: [] } : {}) })}
          options={ops.map((op) => ({ value: op, label: opLabel(op, field.type) }))} />
      )}
      <ValueInput field={field} draft={d} set={set} autoFocus suggest={suggest} />
      <div className="flex flex-wrap items-center justify-end gap-2 border-t border-neutral-100 pt-2">
        <Hint as="span" className="mr-auto">Enter adds · Enter again searches</Hint>
        {onAllFields && <Button type="button" variant="ghost" size="sm" onClick={onAllFields}>All fields…</Button>}
        <Button type="button" variant="secondary" size="sm" onClick={() => setD(cleared(d, true))}>Clear</Button>
        <Button type="submit" size="sm">Search</Button>
      </div>
    </form>
  )
}

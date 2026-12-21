import { ArrowDown, ArrowUp, Copy, Plus, Trash2 } from 'lucide-react'
import { useEffect, useId, useRef, type ReactNode } from 'react'
import { HelpTip } from '../help'
import type { RuleAtom, RuleFieldInfo } from '../identity/client'
import { arity, blankValue, describe, opWords, toNode, type Group, type GroupMode, type Item } from '../identity/dataRules'
import { Segmented } from '../primitives/ChoiceControls'
import { IconButton } from '../primitives/IconButton'
import { RadioList } from '../primitives/RadioList'
import { Select } from '../primitives/Select'
import { Button } from '../primitives/shell'
import { MODE_NOTE, opNote, variableNote } from './criteriaNotes'
import { isVar, LITERAL, newLine } from './criteriaLine'
import { DaysInput, ValueInput } from './CriteriaValue'

const MODES = [{ value: 'all', label: 'All of these' }, { value: 'any', label: 'Any of these' }, { value: 'none', label: 'None of these' }]
const ANY_FIELD = 'One of the record\'s own fields. The choices below are how it can be compared.'
const icon = 'h-4 w-4'

/** The criteria editor's roomy layout (components.md §1 and §8; CriteriaEditor `layout="blocks"`): the same group, one block
 *  per condition. A group inside it is edited in the compact layout (`inner`): one editor, not two. */
export function CriteriaBlocks({ group, onChange, fields, disabled, notes, groups, hideAdd, inner }: {
  group: Group; onChange: (g: Group) => void; fields: RuleFieldInfo[]; disabled?: boolean; notes: boolean
  /** Whether a block may be a group of its own. */
  groups: boolean
  hideAdd?: boolean
  inner: (g: Group, set: (g: Group) => void) => ReactNode
}) {
  const box = useRef<HTMLDivElement>(null)
  const modeNote = useId()
  const { items, mode } = group
  // Where the focus goes once the blocks are drawn again; more blocks than before and nothing asked: the last (added outside).
  const next = useRef<number | null>(null)
  const count = useRef(items.length)
  useEffect(() => {
    const to = next.current ?? (items.length > count.current ? items.length - 1 : null)
    next.current = null
    count.current = items.length
    if (to === null) return
    const el = box.current?.querySelectorAll<HTMLElement>(':scope > [data-criteria-block]')[to]
    el?.focus({ preventScroll: true })
    el?.scrollIntoView?.({ block: 'nearest' })
  }, [items])
  const put = (list: Item[], focus?: number) => { next.current = focus ?? null; onChange({ ...group, items: list }) }
  const swap = (i: number, by: -1 | 1) => {
    const list = [...items]
    ;[list[i], list[i + by]] = [list[i + by], list[i]]
    put(list, i + by)
  }
  const heading = (i: number) => (i === 0 ? (mode === 'none' ? 'If none of these' : 'If') : mode === 'all' ? 'And' : 'Or')
  return (
    <div ref={box} role="group" aria-label="Condition" className="flex flex-col divide-y divide-neutral-200">
      {(items.length >= 2 || mode === 'none') && (
        <div className="pb-4">
          <p className="mb-1 text-sm font-medium text-neutral-700">A record matches when it meets</p>
          <Segmented aria-label="Combine the criteria" value={mode} options={MODES} disabled={disabled} aria-describedby={notes ? modeNote : undefined}
            onChange={(m) => onChange({ ...group, mode: m as GroupMode })} />
          {notes && <p id={modeNote} className="mt-1 text-xs text-neutral-600">{MODE_NOTE[mode]}</p>}
        </div>
      )}
      {items.map((item, i) => {
        const said = describe(item.kind === 'line' ? item.atom : toNode(item), fields)
        const set = (x: Item) => onChange({ ...group, items: items.map((y, j) => (j === i ? x : y)) })
        return (
          <div key={i} role="group" aria-label={`${heading(i)}: ${said}`} tabIndex={-1} data-criteria-block
            className="flex flex-col -mx-2 gap-3 rounded px-2 py-4 focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-primary-600">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-semibold text-neutral-900">{heading(i)}</h3>
              <IconButton label={`Remove: ${said}`} icon={<Trash2 className={`${icon} text-danger-700`} />} disabled={disabled}
                onClick={() => put(items.filter((_, j) => j !== i), items.length > 1 ? Math.max(i - 1, 0) : undefined)} />
            </div>
            {item.kind === 'line'
              ? <Block atom={item.atom} fields={fields} disabled={disabled} notes={notes} onChange={(atom) => set({ kind: 'line', atom })} />
              : inner(item, set)}
            <div className="flex justify-end gap-1">
              <IconButton label={`Duplicate: ${said}`} icon={<Copy className={icon} />} disabled={disabled}
                onClick={() => put([...items.slice(0, i + 1), structuredClone(item), ...items.slice(i + 1)], i + 1)} />
              <IconButton label={`Move up: ${said}`} icon={<ArrowUp className={icon} />} disabled={disabled || i === 0} onClick={() => swap(i, -1)} />
              <IconButton label={`Move down: ${said}`} icon={<ArrowDown className={icon} />} disabled={disabled || i === items.length - 1} onClick={() => swap(i, 1)} />
            </div>
          </div>
        )
      })}
      {(!hideAdd || groups) && (
        <div className="flex flex-wrap gap-2 pt-4">
          {!hideAdd && <Button type="button" size="sm" variant="secondary" disabled={disabled || !fields.length}
            onClick={() => put([...items, newLine(fields)], items.length)}><Plus className={icon} />Add criteria</Button>}
          {groups && <Button type="button" size="sm" variant="ghost" disabled={disabled || !fields.length}
            onClick={() => put([...items, { kind: 'group', mode: 'any', items: [newLine(fields)] }], items.length)}><Plus className={icon} />Add a group of criteria</Button>}
        </div>
      )}
    </div>
  )
}

/** One condition: which field, how it compares (each way with its note), and the value under the way chosen. */
function Block({ atom, onChange, fields, disabled, notes }: {
  atom: RuleAtom; onChange: (a: RuleAtom) => void; fields: RuleFieldInfo[]; disabled?: boolean; notes: boolean
}) {
  const id = useId()
  const field = fields.find((f) => f.name === atom.field)
  const vars = (field?.variables ?? []).filter((v) => v.ops.includes(atom.op) && arity(atom.op) !== 'two')
  const value = atom.value
  const note = notes && isVar(value) ? variableNote(value.var) : ''
  return (
    <>
      <div>
        <div className="mb-1 flex items-center justify-between text-sm">
          <label htmlFor={id} className="font-medium text-neutral-700">What to look at</label>
          <HelpTip entry={{ title: field?.label ?? atom.field, body: field?.help || ANY_FIELD }} label={`Help: ${field?.label ?? atom.field}`}
            className="font-medium text-primary-700 underline">Help</HelpTip>
        </div>
        <Select id={id} aria-label="Field" className="w-full" value={atom.field} disabled={disabled} options={fields.map((f) => ({ value: f.name, label: f.label }))}
          onChange={(name) => {
            const f = fields.find((x) => x.name === name)
            if (!f) return
            const op = f.ops.includes(atom.op) ? atom.op : f.ops.includes('eq') ? 'eq' : f.ops[0]
            onChange({ field: f.name, op, value: blankValue(op) })
          }} />
      </div>
      <RadioList label="How it compares" value={atom.op} disabled={disabled} onChange={(op) => onChange({ ...atom, op, value: blankValue(op) })}
        options={(field?.ops ?? []).map((op) => ({
          value: op, label: opWords(op, field?.kind), note: notes ? opNote(op, field?.kind) || undefined : undefined,
          children: arity(op) === 'none' ? undefined : (
            <div className="flex flex-col gap-2 [&>*]:w-full" data-criteria-value>
              {vars.length > 0 && (
                <Select aria-label="Value from" className="w-full" value={isVar(value) ? value.var : LITERAL} disabled={disabled}
                  options={[{ value: LITERAL, label: 'A value' }, ...vars.map((v) => ({ value: v.name, label: v.label }))]}
                  onChange={(s) => onChange({ ...atom, value: s === LITERAL || s === null ? blankValue(op) : { var: s } })} />
              )}
              {note && <p className="text-xs text-neutral-600">{note}</p>}
              {isVar(value) ? <DaysInput atom={atom} onChange={onChange} disabled={disabled} />
                : field && <ValueInput field={field} op={op} value={value} disabled={disabled} onChange={(v) => onChange({ ...atom, value: v })} />}
            </div>
          ),
        }))} />
    </>
  )
}

import { useEffect, useState } from 'react'
import { useLookup } from '../patterns/useRecord'
import { Checkbox } from '../primitives/Checkbox'
import { Segmented } from '../primitives/ChoiceControls'
import { DateInput, NumberInput } from '../primitives/FieldInputs'
import { Cluster, Stack } from '../primitives/Layout'
import { Select } from '../primitives/Select'
import { Button } from '../primitives/shell'
import { Text } from '../primitives/Text'
import { ConditionBuilder } from './ConditionBuilder'
import type { AccessEntity, DataPreview, DataRuleOwner, DataRuleType, IdentityClient, RuleNode, ScopeAction, ScopeMode } from './client'
import {
  actionLabel, dayWords, hasLimits, insideOf, isMove, movesOf, limitWords, sameScope, templates, yoursOf, type BlockLimits, type ScopeBlock, type ScopeState,
} from './accessModel'
import { describe, incomplete, toGroup, toNode, type Group } from './dataRules'

/** What the panel holds now, for whoever closes it: `value` null while the condition is unfinished. */
export interface PanelState { value: ScopeState | null; dirty: boolean }

const AS_YOU = 'as-you'

/** One block being edited: its condition as groups, its limits, and (as saved) where its window stands. */
interface EditBlock { root: Group; limits: BlockLimits; label?: string | null; saved?: ScopeBlock }
const limitsText = (l: BlockLimits) => JSON.stringify([l.valid_from || null, l.valid_until || null, [...(l.zones ?? [])].sort(), l.max_rows ?? null])

/** A block's limits (P1.2 slice 3): the window (business days; until: its last day), the zones it counts from, and on
 *  Export the cap. Nothing here widens what you may give: the server checks each against your own (§8). */
function LimitsEditor({ limits, onChange, zones, cap, window = true, n }: {
  limits: BlockLimits; onChange: (l: BlockLimits) => void; zones: string[]; cap: boolean; window?: boolean; n: string
}) {
  const set = (k: keyof BlockLimits, v: unknown) => onChange({ ...limits, [k]: v === '' ? null : v })
  return (
    <Cluster gap={2} className="text-sm">
      {window && <>
        <label className="flex items-center gap-1">From
          <DateInput aria-label={`${n}: counts from (first day)`} className="w-40" value={limits.valid_from ?? ''}
            onChange={(e) => set('valid_from', e.target.value)} /></label>
        <label className="flex items-center gap-1">Until
          <DateInput aria-label={`${n}: counts until (last day)`} className="w-40" value={limits.valid_until ?? ''}
            onChange={(e) => set('valid_until', e.target.value)} /></label>
        {zones.map((z) => (
          <Checkbox key={z} label={`Only from ${z}`} checked={!!limits.zones?.includes(z)}
            onCheckedChange={(on) => {
              const next = new Set(limits.zones ?? [])
              if (on) next.add(z); else next.delete(z)
              set('zones', next.size ? [...next].sort() : null)
            }} />
        ))}
      </>}
      {cap && <label className="flex items-center gap-1">At most
        <NumberInput aria-label={`${n}: at most rows per export`} className="w-28" min={1} value={limits.max_rows ?? ''}
          onChange={(e) => set('max_rows', e.target.value === '' ? null : Number(e.target.value))} /> rows</label>}
    </Cluster>
  )
}

/** The preview in words. View: of the rows you can see. Edit, Delete, Export: counted inside the holder's own View
 *  ("Eve may edit 19 of the 24 rows they see"), or, as you, inside this View among the rows you can see. A
 *  transition's ("approve"): inside Edit. */
export function previewWords(p: DataPreview, read: boolean, shortDo: string, inside: 'Edit' | 'View' = 'View'): string {
  if (read) return `${p.for ? `For ${p.for}` : 'As you'}: this shows ${p.rows} of the ${p.of} rows you can see`
  if (p.within === 'theirs' && p.for) return `${p.for} may ${shortDo} ${p.rows} of the ${p.of} rows they see`
  return `As you: of the ${p.of} rows you can see, holders may ${shortDo} ${p.rows} (inside this ${inside})`
}

export function ScopePanel({ client, owner, ownerId, entity, type, action = 'read', value, zones = [], onApply, onClose, onState }: {
  client: IdentityClient; owner: DataRuleOwner; ownerId: number; entity: AccessEntity; type: DataRuleType | undefined
  action?: ScopeAction
  /** The configured network zones (what a block may count from). */
  zones?: string[]
  value: ScopeState; onApply: (s: ScopeState) => void; onClose: () => void; onState: (s: PanelState) => void
}) {
  const [mode, setMode] = useState<ScopeMode>(value.mode)
  const [blocks, setBlocks] = useState<EditBlock[]>(() => value.mode === 'conditions'
    ? value.blocks.map((b) => ({ root: toGroup(b.condition), limits: b.limits ?? {}, label: b.label, saved: b }))
    : [{ root: toGroup(null), limits: {} }])
  // All's limits, or Same as View's cap (Export)
  const [plain, setPlain] = useState<BlockLimits>(value.mode !== 'conditions' ? value.blocks[0]?.limits ?? {} : {})
  const [active, setActive] = useState(0)  // the block a template fills
  const put = (i: number, b: Partial<EditBlock>) => setBlocks((bs) => bs.map((x, j) => (j === i ? { ...x, ...b } : x)))
  const holders = useLookup(['identity', 'holders', owner, ownerId], () => client.holders(owner, ownerId), { retry: false, errors: 'inline' })
  const [forWho, setForWho] = useState<string | null>(null)
  const people = holders.data ?? []
  const who = forWho ?? (people[0] ? String(people[0].id) : AS_YOU)
  const forUser = who === AS_YOU ? null : Number(who)
  const fields = type?.fields ?? []
  const nodes = blocks.map((b) => toNode(b.root))
  const several = blocks.length > 1
  const missing = mode !== 'conditions' ? null : blocks.map((b, i) => {
    const why = nodes[i] === null ? 'Add a condition first.' : incomplete(b.root)
    return why && several ? `Rows ${i + 1}: ${why}` : why
  }).find(Boolean) ?? null
  const kept = (b: EditBlock, l: BlockLimits): Pick<ScopeBlock, 'status' | 'days_left'> =>  // the window's state, while unchanged
    b.saved && limitsText(b.saved.limits ?? {}) === limitsText(l) ? { status: b.saved.status, days_left: b.saved.days_left } : {}
  const tidy = (l: BlockLimits): BlockLimits | undefined => (hasLimits(l) ? l : undefined)
  const current: ScopeState | null = missing ? null
    : mode === 'conditions' ? { mode, blocks: blocks.map((b, i) => ({ condition: nodes[i], limits: tidy(b.limits), label: b.label ?? null, ...kept(b, b.limits) })) }
    : mode === 'all' ? { mode, blocks: [{ condition: null, limits: tidy(plain), label: value.mode === 'all' ? value.blocks[0]?.label ?? null : null }] }
    : mode === 'same' && action === 'export' && plain.max_rows != null ? { mode, blocks: [{ condition: null, limits: { max_rows: plain.max_rows } }] }
    : { mode, blocks: [] }
  const dirty = current === null || !sameScope(current, value)
  const condition: RuleNode | null = mode !== 'conditions' || missing ? null
    : nodes.length === 1 ? nodes[0] : { any: nodes as RuleNode[] }
  useEffect(() => { onState({ value: current, dirty }) })
  const read = action === 'read'
  const verb = actionLabel(entity, action)
  const move = isMove(action) ? movesOf(entity).find((m) => m.action === action) : undefined
  const inside = insideOf(action)
  const shortDo = move ? move.verb : action === 'write' ? 'edit' : action === 'delete' ? 'delete' : action === 'export' ? 'export' : 'see'
  const doWords = action === 'write' ? 'edit (and create)' : action === 'delete' ? 'delete or deactivate' : shortDo
  // View counts any mode; another action only its conditions (the rows of View that also match them)
  const counted = !missing && (read || mode === 'conditions') && mode !== 'same'
  const key = counted ? ['identity', 'data-preview', owner, ownerId, entity.record_type, action, mode, JSON.stringify(condition), forUser] : null
  const preview = useLookup(key, () => client.previewDataCell(owner, ownerId, entity.record_type, mode as 'all' | 'conditions' | 'none', condition, forUser, action),
    { retry: false, errors: 'inline' })
  const ts = templates(type, yoursOf(entity, action), action)
  const noneLabel = owner === 'role' ? 'None' : 'Adds nothing'
  const states = fields.filter((f) => f.role === 'state').map((f) => f.label)
  const holderLabel = (h: (typeof people)[number]) => h.direct ? h.display_name
    : `${h.display_name} (via ${h.via.map((v) => v.member_of ? `${v.org_unit_name}, in ${v.member_of}` : v.org_unit_name).join('; ')})`
  return (
    <Stack gap={3}>
      {read ? (
        <Text size="sm" tone="muted">Which {entity.label} rows this {owner === 'role' ? 'role gives its holders' : 'unit adds for its members'} to
          View.</Text>
      ) : (
        <Text size="sm" tone="muted">{owner === 'role' ? 'Holders' : 'Members'} may {doWords} only rows they can {move ? 'edit' : 'view'}. Choose which.
          {action !== 'export' && states.length > 0 && ` ${states.join(', ')}: judged by the row as it stands before the change.`}</Text>
      )}
      <Segmented aria-label="Which rows" value={mode} onChange={(m) => setMode(m as ScopeMode)}
        options={read
          ? [{ value: 'none', label: noneLabel }, { value: 'all', label: 'All' }, { value: 'conditions', label: 'Conditions' }]
          : [{ value: 'same', label: `Same as ${inside}` }, { value: 'none', label: noneLabel }, { value: 'conditions', label: 'Conditions' }]} />
      {ts.length > 0 && (
        <Cluster gap={1}>
          <Text size="xs" tone="muted">Start from:</Text>
          {ts.map((t) => (
            <Button key={t.value} type="button" size="sm" variant="secondary"
              onClick={() => { setMode('conditions'); put(Math.min(active, blocks.length - 1), { root: toGroup(t.condition) }) }}>{t.label}</Button>
          ))}
        </Cluster>
      )}
      {mode === 'conditions' && blocks.map((b, i) => {
        const n = several ? `Rows ${i + 1}` : 'These rows'
        const expired = b.saved?.status === 'expired' && limitsText(b.saved.limits ?? {}) === limitsText(b.limits)
        return (
          <section key={i} aria-label={n} onFocusCapture={() => setActive(i)}
            className={`flex flex-col gap-3 ${several || hasLimits(b.limits) ? `rounded border border-neutral-200 p-2 ${expired ? 'opacity-60' : ''}` : ''}`}>
            {(several || expired) && (
              <Cluster gap={2} justify="between" className="mb-1">
                <Text size="sm" className="font-medium">{n}{b.label ? ` · ${b.label}` : ''}
                  {expired && ` · expired ${dayWords(b.limits.valid_until!)}: counts for nobody until retired (remove it)`}</Text>
                {several && <Button type="button" size="sm" variant="ghost" onClick={() => {
                  setBlocks((bs) => bs.filter((_x, j) => j !== i)); setActive(0)
                }}>Remove {n}</Button>}
              </Cluster>
            )}
            <ConditionBuilder value={b.root} onChange={(root) => put(i, { root })} fields={fields} maxDepth={move ? 1 : undefined} />
            <LimitsEditor n={n} limits={b.limits} onChange={(limits) => put(i, { limits })} zones={zones} cap={action === 'export'} />
          </section>
        )
      })}
      {mode === 'conditions' && (
        <Cluster gap={2}>
          <Button type="button" size="sm" variant="secondary" onClick={() => {
            setBlocks((bs) => [...bs, { root: toGroup(null), limits: {} }]); setActive(blocks.length)
          }}>Add more rows</Button>
          <Text size="xs" tone="muted">Each set of rows counts on its own (Any of): a temporary one beside a lasting one.</Text>
        </Cluster>
      )}
      {mode === 'all' && <LimitsEditor n="All" limits={plain} onChange={setPlain} zones={zones} cap={false} />}
      {mode === 'same' && action === 'export' && (
        <LimitsEditor n="Same as View" limits={plain} onChange={(l) => setPlain({ max_rows: l.max_rows ?? null })} zones={[]} cap window={false} />
      )}
      <Text size="sm">
        {mode === 'all' ? `Every ${entity.label} row.` : mode === 'same' ? `${verb}: the rows of ${inside}.`
          : mode === 'none' ? (owner === 'role' ? 'No rows.' : 'Nothing added.')
          : condition === null ? 'No condition yet.' : `${read ? 'Rows' : `Rows of ${inside}`} where ${describe(condition, fields)}.`}
        {current && current.blocks.some((b) => hasLimits(b.limits)) && ` ${current.blocks.filter((b) => hasLimits(b.limits))
          .map((b) => limitWords(b).join(', ')).join('; ')}.`}
      </Text>
      {mode === 'conditions' && <Text size="xs" tone="muted">“Me” and “My units” mean each holder in turn, not you.</Text>}
      {counted && <Cluster gap={2}>
        <Text size="sm">Preview for</Text>
        <Select aria-label="Preview for" value={who} className="w-64" onChange={(v) => setForWho(v ?? AS_YOU)}
          options={[...people.map((h) => ({ value: String(h.id), label: holderLabel(h) })), { value: AS_YOU, label: 'You (as you see them)' }]} />
      </Cluster>}
      {(counted || missing) && <Text size="sm" tone="muted">
        {missing ?? (preview.data
          ? `${previewWords(preview.data, read, shortDo, inside)}${current?.blocks.some((b) => hasLimits(b.limits)) ? ' (windows, zones and caps aside)' : ''}.`
          : preview.isError ? 'The preview is not available for this condition or person.' : 'Counting…')}
        {people.length === 0 && holders.isSuccess && ` Nobody ${owner === 'role' ? 'holds this role' : 'is in this unit'} yet.`}
      </Text>}
      <Cluster gap={2} justify="end">
        <Button type="button" variant="secondary" size="sm" onClick={onClose}>Close</Button>
        <Button type="button" size="sm" disabled={!current} title={missing ?? undefined}
          onClick={() => current && onApply(current)}>Apply</Button>
      </Cluster>
    </Stack>
  )
}

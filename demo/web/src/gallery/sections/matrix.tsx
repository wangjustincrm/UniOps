import { useState } from 'react'
import { ChangeBar, ChipPopover, MatrixGrid, SidePanel, Stack, Text, rollUp, type MatrixCell, type MatrixRow } from '@uniops/base-ui'
import type { GallerySection } from '../types'
import { Sample } from '../Sample'

// A matrix of rows × columns that is the screen (≈ a permission matrix): a garden's beds × chores, so nothing here is
// about any module. Each cell is a chip (a short state) that opens its choices; "A schedule…" opens the side panel;
// every change waits in the change bar until Save (with a reason).

const BEDS: MatrixRow[] = [
  { id: 'veg', label: 'Vegetables', children: [
    { id: 'beans', label: 'Beans' }, { id: 'kale', label: 'Kale' },
    { id: 'kale-seedlings', label: 'Kale seedlings', line: true, note: 'follow Kale' },
  ] },
  { id: 'herbs', label: 'Herbs', children: [{ id: 'mint', label: 'Mint' }, { id: 'basil', label: 'Basil' }] },
]
const CHORES = [{ id: 'water', label: 'Water' }, { id: 'weed', label: 'Weed' }, { id: 'pick', label: 'Pick' }]
const CHOICES = [{ value: 'never', label: 'Never' }, { value: 'daily', label: 'Daily' }, { value: 'weekly', label: 'Weekly', hint: 'on Sundays' }]
const START: Record<string, string> = { 'beans:water': 'daily', 'kale:water': 'weekly', 'mint:water': 'daily', 'basil:pick': 'weekly' }
const LOCKED: Record<string, string> = { 'basil:pick': 'Only the head gardener changes when basil is picked.' }
const leaves = (id: string) => BEDS.find((b) => b.id === id)?.children?.filter((c) => !c.line).map((c) => c.id) ?? [id]
const some = (row: string, col: string, d: Record<string, string>) => {
  const all = rollUp(leaves(row).map((r) => (d[`${r}:${col}`] ?? 'never') !== 'never'))
  return all === 'mixed' ? 'Some' : all ? 'All' : 'None'
}
const word = (v: string | undefined) => CHOICES.find((c) => c.value === (v ?? 'never'))?.label ?? v ?? 'Never'

function GardenSample() {
  const [saved, setSaved] = useState(START)
  const [draft, setDraft] = useState(START)
  const [open, setOpen] = useState<string | null>(null)
  const [panel, setPanel] = useState<string | null>(null)
  const [selection, setSelection] = useState<MatrixCell[]>([])
  const id = (row: string, col: string) => `${row}:${col}`
  const set = (k: string, v: string) => { if (!LOCKED[k]) setDraft((d) => ({ ...d, [k]: v })) }
  const changes = Object.keys({ ...saved, ...draft }).filter((k) => (saved[k] ?? 'never') !== (draft[k] ?? 'never'))
    .map((k) => ({ id: k, text: `${k.replace(':', ' › ')}: ${word(saved[k])} → ${word(draft[k])}`, kind: 'change' as const }))
  return (
    <SidePanel open={panel !== null} title={`${panel?.replace(':', ' › ') ?? ''}: a schedule`} onClose={() => setPanel(null)}
      panel={<Text size="sm">A schedule of its own (a condition, a window…) is edited here, beside the matrix, which stays usable.</Text>}>
      <Stack gap={2}>
        <MatrixGrid ariaLabel="Garden chores" rowHeader="Bed" rows={BEDS} columns={CHORES} selection={selection} onSelectionChange={setSelection}
          onToggle={({ row, col }) => leaves(row).forEach((r) => set(id(r, col), (draft[id(r, col)] ?? 'never') === 'never' ? 'daily' : 'never'))}
          onOpen={({ row, col }) => setOpen(id(row, col))}
          cellLabel={(row, c) => `${row.label}, ${c.label}: ${row.children ? some(row.id, c.id, draft) : word(draft[id(row.id, c.id)])}${LOCKED[id(row.id, c.id)] ? `. Locked: ${LOCKED[id(row.id, c.id)]}` : ''}`}
          cellClassName={(row, c) => (changes.some((x) => x.id === id(row.id, c.id)) ? 'bg-warning-50' : undefined)}
          renderCell={({ row, column, group }) => {
            if (group) return <Text size="xs" tone="muted">{some(row.id, column.id, draft)}</Text>
            const k = id(row.id, column.id)
            return (
              <ChipPopover label={`${row.label}, ${column.label}: ${word(draft[k])}`} tabIndex={-1} open={open === k}
                onOpenChange={(o) => setOpen(o ? k : null)} value={draft[k] ?? 'never'} choices={CHOICES} onChoose={(v) => set(k, v)}
                lockedReason={LOCKED[k]} more={{ label: 'A schedule…', onSelect: () => setPanel(k) }}
                tone={(draft[k] ?? 'never') === 'never' ? undefined : 'border-success-200 bg-success-50 text-success-800'}>
                {word(draft[k])}
              </ChipPopover>
            )
          }} />
        <Text size="xs" tone="muted">{selection.length ? `${selection.length} cells selected (Escape clears)` : 'Shift + arrows or Shift + click select a rectangle.'}</Text>
        <ChangeBar changes={changes} onDiscard={() => setDraft(saved)} onSave={() => setSaved(draft)} />
      </Stack>
    </SidePanel>
  )
}

export const matrix: GallerySection = {
  id: 'matrix',
  title: 'Matrix screens',
  intro: 'A matrix that is the whole screen (a role’s access, a plan’s features): MatrixGrid draws a tree of rows × columns as one ARIA '
    + 'grid (arrows, Home / End, PageUp / PageDown, ← / → on a group, Space and Enter are the page’s; cards when narrow). A cell holds '
    + 'a ChipPopover; its detail opens in a SidePanel beside the grid; ChangeBar keeps every change until one Save with a reason.',
  shows: ['MatrixGrid', 'ChipPopover', 'SidePanel', 'ChangeBar'],
  Demo: () => (
    <Sample name="MatrixGrid" use="Beds × chores: Space ticks (Daily / Never), Enter opens the chip; Basil › Pick is locked; ChipPopover, SidePanel and ChangeBar inside">
      <GardenSample />
    </Sample>
  ),
}

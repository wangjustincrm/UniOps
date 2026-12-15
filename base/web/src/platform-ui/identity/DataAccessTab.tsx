import { useState } from 'react'
import { useCan } from '../patterns/permissions'
import { QueryState } from '../patterns/QueryState'
import { Section } from '../patterns/Section'
import { useLookup } from '../patterns/useRecord'
import { Stack } from '../primitives/Layout'
import { Text } from '../primitives/Text'
import { Badge } from '../primitives/shell'
import { DataCellDialog } from './DataCellDialog'
import type { DataCellRead, DataCells, DataRuleOwner, DataRuleType, IdentityClient, RuleNode } from './client'
import { describe } from './dataRules'

const LATER = ['Edit', 'Delete', 'Export']

/** What a Read cell says: None / All / the conditions in words (several blocks: any of them). */
function readState(cell: DataCellRead, type: DataRuleType, owner: DataRuleOwner): { label: string; detail?: string } {
  if (cell.blocks.some((b) => b.mode === 'all')) return { label: 'All' }
  const conditions = cell.blocks.filter((b) => b.mode === 'conditions' && b.condition).map((b) => b.condition as RuleNode)
  if (conditions.length === 0) return { label: owner === 'role' ? 'None' : 'Adds nothing' }
  const words = describe(conditions.length === 1 ? conditions[0] : { any: conditions }, type.fields)
  return { label: 'Conditions', detail: words }
}

/** A role's or a unit's Data access (P1.2 §1): per entity that opted in, which rows the owner gives for Read, Edit,
 *  Delete and Export. Read is live (click it to change it); the others follow Read for now ("Same as read"). A cell is
 *  greyed when the owner does not give the entity's key: a rule there would give nothing. */
export function DataAccessTab({ client, owner, ownerId }: { client: IdentityClient; owner: DataRuleOwner; ownerId: number }) {
  const types = useLookup(['identity', 'data-rule-types'], client.dataRuleTypes)
  const cells = useLookup(['identity', 'data-cells', owner, ownerId], () => client.dataCells(owner, ownerId))
  return (
    <QueryState q={types}>
      {(ts) => (
        <QueryState q={cells}>
          {(cs) => <Table client={client} owner={owner} ownerId={ownerId} types={ts} cells={cs} />}
        </QueryState>
      )}
    </QueryState>
  )
}

function Table({ client, owner, ownerId, types, cells }: {
  client: IdentityClient; owner: DataRuleOwner; ownerId: number; types: DataRuleType[]; cells: DataCells
}) {
  const canManage = useCan('identity.data_rules.manage')
  const [open, setOpen] = useState<string | null>(null)
  const editing = open ? types.find((t) => t.key === open) : undefined
  const editingCell = open ? cells.cells.find((c) => c.record_type === open) : undefined
  if (types.length === 0) {
    return <Section title="Data access"><Text size="sm" tone="muted">No entity has data access rules yet.</Text></Section>
  }
  return (
    <Section title="Data access">
      <Stack gap={3}>
        <Text size="sm" tone="muted">
          {owner === 'role'
            ? 'Which rows this role gives, per entity. A person sees the rows of any of their roles; a permission given to a person directly gives no rows.'
            : "What this unit adds to the roles it gives its members (and the members of the units below it)."}
          {!cells.owner_active && ' Retired or archived: these rules count for nothing.'}
        </Text>
        <div className="overflow-x-auto">
          <table className="w-full text-sm" aria-label="Data access">
            <thead>
              <tr className="border-b border-neutral-200 text-left text-neutral-600">
                <th className="py-2 pr-3 font-medium">Entity</th>
                <th className="py-2 pr-3 font-medium">Read</th>
                {LATER.map((h) => <th key={h} className="py-2 pr-3 font-medium">{h}</th>)}
              </tr>
            </thead>
            <tbody>
              {types.map((t) => {
                const cell = cells.cells.find((c) => c.record_type === t.key)
                if (!cell) return null
                const state = readState(cell, t, owner)
                const why = cell.gives_key ? null : `This ${owner === 'role' ? 'role' : 'unit'} does not give ${cell.key_label ?? cell.key}.`
                const editable = canManage && cells.owner_active && !why
                return (
                  <tr key={t.key} className="border-b border-neutral-100 align-top">
                    <th scope="row" className="py-2 pr-3 text-left font-medium">{t.label}</th>
                    <td className="py-2 pr-3">
                      {why ? (
                        <Text size="sm" tone="muted">— {why}{cell.blocks.length ? ' A rule kept here gives nothing.' : ''}</Text>
                      ) : (
                        <button type="button" disabled={!editable} onClick={() => setOpen(t.key)}
                          aria-label={`${t.label}, Read: ${state.label}${state.detail ? `: ${state.detail}` : ''}${editable ? '. Change' : ''}`}
                          className="flex max-w-md flex-col items-start gap-1 rounded-md px-2 py-1 text-left hover:bg-neutral-100 disabled:cursor-default disabled:hover:bg-transparent">
                          <Badge variant={state.label === 'All' ? 'success' : state.label === 'Conditions' ? 'info' : 'neutral'}>{state.label}</Badge>
                          {state.detail && <span className="text-neutral-700">{state.detail}</span>}
                        </button>
                      )}
                    </td>
                    {LATER.map((h) => (
                      <td key={h} className="py-2 pr-3">
                        <Text size="sm" tone="muted">{why ? '—' : 'Same as read'}</Text>
                      </td>
                    ))}
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      </Stack>
      {editing && editingCell && (
        <DataCellDialog client={client} owner={owner} ownerId={ownerId} ownerLabel={cells.owner_label}
          type={editing} cell={editingCell} onOpenChange={(o) => { if (!o) setOpen(null) }} />
      )}
    </Section>
  )
}

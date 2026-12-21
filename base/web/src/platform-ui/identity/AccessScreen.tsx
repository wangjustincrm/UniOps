import { useRef, useState, type ReactNode } from 'react'
import { ChangeBar } from '../patterns/ChangeBar'
import { useNotices } from '../patterns/notices'
import { useCan } from '../patterns/permissions'
import { QueryState } from '../patterns/QueryState'
import { useLookup } from '../patterns/useRecord'
import { businessErrorOf } from '../resource/businessError'
import { ask } from '../primitives/ask'
import { Callout } from '../primitives/Callout'
import { Checkbox } from '../primitives/Checkbox'
import { Cluster, Stack } from '../primitives/Layout'
import { Select } from '../primitives/Select'
import { SidePanel } from '../primitives/SidePanel'
import { Text } from '../primitives/Text'
import { AccessMatrix, accessRows, type RowRef } from './AccessMatrix'
import { IDENTITY_ERRORS, type AccessRead, type AccessRefusal, type DataRuleType, type IdentityClient, type ScopeAction } from './client'
import { EMPTY_DRAFT, actionLabel, changeLines, hasScope, isGiven, isTemporary, keyIndex, movesOf, scopeOf, setScope, toPatch, type ColId, type Draft, type KeyInfo } from './accessModel'
import { ScopePanel, type PanelState } from './ScopePanel'
import { FieldsPanel, PersonFields, withFieldsButtons } from './FieldsPanel'
import { fieldPatch } from './fieldsModel'

export interface AccessScreenSlots {
  /** Beside the matrix's own controls (View as, Compare, Copy from, Clone, Advanced). */
  toolbar?: (ctx: { read: AccessRead; draft: Draft; setDraft: (d: Draft) => void }) => ReactNode
  /** Which rows to show (filters). */
  keep?: (ref: RowRef, ctx: { draft: Draft; read: AccessRead }) => boolean
  /** A tint and words per cell beside the draft's (Compare). */
  extra?: (read: AccessRead) => ((ref: RowRef, col: ColId) => { className?: string; words?: string; node?: ReactNode } | null) | undefined
  /** Instead of the matrix (Advanced: all keys): its changes go into the same draft, change bar and reason. */
  replace?: (ctx: { read: AccessRead; draft: Draft; setDraft: (d: Draft) => void; idx: Map<string, KeyInfo> }) => ReactNode
}

/** A role's or a unit's whole access on one screen (role-management-ux.md, option C): the matrix, the side panel for a
 *  View cell's conditions, the role's network zone and Default below it, and the change bar: every change waits there
 *  and is saved as one, with one reason (refused cells are marked; nothing is saved then). A unit's keys are its roles'
 *  (read-only here): only its rows change. */
export function AccessScreen({ client, owner, ownerId, slots = {} }: {
  client: IdentityClient; owner: 'role' | 'org_unit'; ownerId: number; slots?: AccessScreenSlots
}) {
  const read = useLookup(['identity', 'access', owner, ownerId], () => client.access(owner, ownerId))
  const canRules = useCan('identity.data_rules.read')
  const types = useLookup(canRules ? ['identity', 'data-rule-types'] : null, client.dataRuleTypes)
  return (
    <QueryState q={read}>
      {(data) => <Screen client={client} owner={owner} read={data} types={types.data ?? []} slots={slots} />}
    </QueryState>
  )
}

/** A person's access (role-management-ux.md: Users → a person → Access): the same matrix, read-only, with their result
 *  per cell; a chip opens each source that gives the key and its rows — View's, and Edit's, Delete's, Export's. */
export function PersonAccess({ client, userId }: { client: IdentityClient; userId: number }) {
  const read = useLookup(['identity', 'access', 'user', userId], () => client.access('user', userId))
  const canRules = useCan('identity.data_rules.read')
  const types = useLookup(canRules ? ['identity', 'data-rule-types'] : null, client.dataRuleTypes)
  return (
    <QueryState q={read}>
      {(data) => (
        <Stack gap={3}>
          <Text size="sm" tone="muted">What {data.owner_label} may do, from their roles, units and own permissions. Click a rows chip to see where it comes from.</Text>
          <AccessMatrix ariaLabel={`${data.owner_label}: access`} read={data} types={types.data ?? []} idx={keyIndex(data)} draft={EMPTY_DRAFT}
            view={accessRows(data)} summary />
          <PersonFields read={data} />
        </Stack>
      )}
    </QueryState>
  )
}

function Screen({ client, owner, read, types, slots }: {
  client: IdentityClient; owner: 'role' | 'org_unit'; read: AccessRead; types: DataRuleType[]; slots: AccessScreenSlots
}) {
  const [draft, setDraftState] = useState<Draft>(EMPTY_DRAFT)
  const [refusals, setRefusals] = useState<AccessRefusal[]>([])
  const [panel, setPanel] = useState<{ rt: string; action: ScopeAction } | null>(null)  // the cell the side panel holds
  const [fieldsOf, setFieldsOf] = useState<string | null>(null)  // or: the entity whose Fields it holds (P1.4)
  const panelState = useRef<PanelState>({ value: null, dirty: false })
  const { notify } = useNotices()
  const idx = keyIndex(read)
  const setDraft = (d: Draft, skipped = 0) => {
    setDraftState(d)
    setRefusals([])
    if (skipped) notify({ tone: 'info', text: `${skipped} locked, left as they were.`, key: 'access-skipped' })
  }
  const [temporaryOnly, setTemporaryOnly] = useState(false)  // §5.2: the entities with a temporary block
  const temporary = (ref: RowRef) => ref.kind === 'entity' && !!ref.e.scope
    && [...(['read', 'write', 'delete', 'export'] as const), ...movesOf(ref.e).map((m) => m.action)].some((a) => hasScope(ref.e, a) && isTemporary(scopeOf(ref.e, draft, a)))
  const view = withFieldsButtons(
    accessRows(read, (ref) => (!slots.keep || slots.keep(ref, { draft, read })) && (!temporaryOnly || ref.kind !== 'entity' || temporary(ref))),
    read, draft.fields, (rt) => { setPanel(null); setFieldsOf(rt) })
  const entity = panel ? read.modules.flatMap((m) => m.entities).find((e) => e.record_type === panel.rt) : undefined
  const fieldsEntity = !panel && fieldsOf ? read.modules.flatMap((m) => m.entities).find((e) => e.record_type === fieldsOf) : undefined
  const type = types.find((t) => t.key === panel?.rt)
  const action = panel?.action ?? 'read'
  const verb = entity ? actionLabel(entity, action) : ''
  const changes = changeLines(read, idx, draft, types, refusals)
  /** Closing the panel (Escape, ×, Close) never loses what it holds: a finished change goes into the unsaved changes,
   *  an unfinished one is dropped only when the person says so. */
  const closePanel = async () => {
    const { value, dirty } = panelState.current
    if (dirty && entity && value) {
      setDraft(setScope(entity, draft, value, action))
      notify({ tone: 'info', text: `${entity.label} › ${verb} rows: kept in your unsaved changes.`, key: 'access-panel' })
    } else if (dirty && !(await ask({ title: 'Drop this unfinished condition?', description: 'It is not complete, so it cannot be kept.',
      confirmLabel: 'Drop it', cancelLabel: 'Keep editing', destructive: true }))) {
      return
    }
    panelState.current = { value: null, dirty: false }
    setPanel(null)
  }
  const save = async (reason: string) => {
    try {
      if (owner === 'role') await client.changeRoleAccess(read.owner_id, { reason, base_version: read.version, ...toPatch(draft) })
      else await client.changeUnitAccess(read.owner_id, { reason, base_version: read.version, scopes: toPatch(draft).scopes ?? [],
        ...(Object.keys(draft.fields ?? {}).length ? { fields: fieldPatch(draft.fields) } : {}) })
      setDraftState(EMPTY_DRAFT)
      setRefusals([])
    } catch (e) {
      const be = businessErrorOf(e)
      if (be?.code === 'role_access.refused') setRefusals((be.details.cells as AccessRefusal[]) ?? [])
      throw e
    }
  }
  return (
    <Stack gap={3}>
      <Cluster gap={2} justify="between">
        <Text size="sm" tone="muted">
          {owner === 'role'
            ? 'Tick a box to give it; click a chip to choose which rows. (Keyboard: Space ticks, Enter opens.)'
            : `What this unit gives its members: its roles’ permissions (${read.roles?.map((r) => r.label).join(', ') || 'none yet'}), and the rows it adds.`}
          {!read.owner_active && ' Retired or archived: this counts for nothing.'}
        </Text>
        <Cluster gap={2}>
          {read.scopes_shown && <Checkbox label="Temporary only" checked={temporaryOnly} onCheckedChange={(on) => setTemporaryOnly(!!on)} />}
          {slots.toolbar?.({ read, draft, setDraft })}
        </Cluster>
      </Cluster>
      {read.locks.keys && owner === 'role' && <Text size="sm" tone="muted">You can read this role, not change its permissions: {read.locks.keys.message}.</Text>}
      {read.unknown.length > 0 && (
        <Callout tone="warning" title="Permissions no module defines any more">
          {read.unknown.join(', ')}: they give nothing. Take them away under Advanced: all keys.
        </Callout>
      )}
      {slots.replace?.({ read, draft, setDraft, idx }) ?? (
        <SidePanel open={!!entity || !!fieldsEntity}
          title={entity ? `${entity.label} · ${verb} rows` : fieldsEntity ? `${fieldsEntity.label} · Fields` : ''}
          onClose={() => { if (entity) void closePanel(); else setFieldsOf(null) }}
          panel={fieldsEntity ? (
            <FieldsPanel entity={fieldsEntity} fields={draft.fields} refusals={refusals} editable={read.owner_active}
              editKey={owner === 'role' ? !!fieldsEntity.cells.edit && isGiven(idx, draft, fieldsEntity.cells.edit.key) : null}
              onChange={(fields) => setDraft({ ...draft, fields })} />
          ) : entity && (
            <ScopePanel key={`${entity.record_type}|${action}`} client={client} owner={owner} ownerId={read.owner_id} entity={entity} type={type}
              action={action} zones={read.zones} value={scopeOf(entity, draft, action)} onClose={() => void closePanel()} onState={(st) => { panelState.current = st }}
              onApply={(s) => { setDraft(setScope(entity, draft, s, action)); panelState.current = { value: null, dirty: false }; setPanel(null) }} />
          )}>
          <AccessMatrix ariaLabel={`${read.owner_label}: access`} read={read} types={types} idx={idx} draft={draft}
            onDraft={read.owner_active ? setDraft : undefined} onOpenPanel={(rt, a) => { setFieldsOf(null); setPanel({ rt, action: a }) }} refusals={refusals} view={view}
            extra={slots.extra?.(read)} />
        </SidePanel>
      )}
      {owner === 'role' && <RoleFooter read={read} draft={draft} setDraft={setDraft} />}
      <ChangeBar changes={changes} onDiscard={() => setDraft(EMPTY_DRAFT)} onSave={save} errorMessages={IDENTITY_ERRORS} />
    </Stack>
  )
}

/** The role's network zone and Default, under the matrix (they are part of the same one change). */
function RoleFooter({ read, draft, setDraft }: { read: AccessRead; draft: Draft; setDraft: (d: Draft) => void }) {
  const zone = draft.zone !== undefined ? draft.zone : read.zone ?? null
  const isDefault = draft.isDefault ?? read.is_default ?? false
  const zones = [...new Set([...read.zones, ...(read.zone ? [read.zone] : [])])]
  const setZone = (z: string | null) => setDraft({ ...draft, zone: z === (read.zone ?? null) ? undefined : z })
  return (
    <Cluster gap={4} className="border-t border-neutral-200 pt-3">
      {zones.length > 0 ? (
        <Cluster gap={2}>
          <Text size="sm">Counts from</Text>
          <Select aria-label="Counts from" value={zone} emptyLabel="Anywhere" className="w-56" disabled={!!read.locks.zone || !read.owner_active}
            onChange={(v) => setZone(v ?? null)} options={zones.map((z) => ({ value: z, label: `${z} only` }))} />
          {read.locks.zone && <Text size="xs" tone="muted">{read.locks.zone.message}</Text>}
        </Cluster>
      ) : <Text size="sm" tone="muted">No network zones are configured: this role counts from anywhere.</Text>}
      <Cluster gap={2}>
        <Checkbox checked={isDefault} disabled={!!read.locks.default || !read.owner_active}
          onCheckedChange={(v) => setDraft({ ...draft, isDefault: v === (read.is_default ?? false) ? undefined : v })}
          label="Default role: given to every new user" />
        {read.locks.default && <Text size="xs" tone="muted">{read.locks.default.message}</Text>}
      </Cluster>
    </Cluster>
  )
}

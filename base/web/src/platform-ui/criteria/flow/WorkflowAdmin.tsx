import { Pencil } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import type { AccessEntity, AccessRefusal, DataRuleType, IdentityClient, MoveAction, ScopeAction } from '../../identity/client'
import { IDENTITY_ERRORS } from '../../identity/client'
import { changeLines, draftSize, EMPTY_DRAFT, hasScope, keyIndex, scopeOf, scopeWords, setScope, templates, toPatch, yoursOf, type Draft, type ScopeState } from '../../identity/accessModel'
import { ScopePanel } from '../../identity/ScopePanel'
import { useHeldPanel } from '../../identity/useHeldPanel'
import { useKeyHolders } from '../../identity/useKeyHolders'
import { ChangeBar } from '../../patterns/ChangeBar'
import { useOpenRecord } from '../../patterns/openRecord'
import { useCan } from '../../patterns/permissions'
import { QueryState } from '../../patterns/QueryState'
import { useLookup } from '../../patterns/useRecord'
import { Button } from '../../primitives/shell'
import { SidePanel } from '../../primitives/SidePanel'
import { Text } from '../../primitives/Text'
import { DisabledReason } from '../../help'
import { businessErrorOf } from '../../resource/businessError'
import type { WorkflowMeta, WorkflowTransition } from '../../resource/listMeta'
import { PersonSteps } from './PersonSteps'
import { useStateCounts, type RecordsOf } from './useStateCounts'
import { WorkflowOverview } from './WorkflowOverview'

type Role = { id: number; label: string }

/** A record type's workflow for its administrators, with which records each role may take a step on (components.md §4,
 *  r3): what a role's Access tab holds for that step, read and changed through the same routes, so it is one setting in
 *  two places. `rolesPage`: where the app has its Roles page. */
export function WorkflowAdmin({ client, workflow, recordType, label = 'Workflow', rolesPage = '/roles', records }: {
  client: IdentityClient; workflow: WorkflowMeta; recordType: string; label?: string; rolesPage?: string
  /** The records' own list and its page: how many stand in each state, a click away from those. */
  records?: RecordsOf
}) {
  const keys = [...new Set(workflow.transitions.flatMap((t) => (t.key ? [t.key] : [])))]
  const holders = useKeyHolders(client, keys)
  // One role at a time: its changes are saved as one, against the version they were made on.
  const [edit, setEdit] = useState<{ role: Role; draft: Draft; refusals: AccessRefusal[] } | null>(null)
  const [panel, setPanel] = useState<{ role: Role; t: WorkflowTransition } | null>(null)
  const held = useHeldPanel()
  const { counts, failed } = useStateCounts(records ?? null, workflow)
  const canRules = useCan('identity.data_rules.read')
  const types = useLookup(canRules ? ['identity', 'data-rule-types'] : null, client.dataRuleTypes)
  const type = types.data?.find((t) => t.key === recordType)
  const actionOf = (t: WorkflowTransition): MoveAction => `move:${workflow.name}.${t.id}`
  const draftFor = (role: Role) => (edit?.role.id === role.id ? edit.draft : EMPTY_DRAFT)
  const setDraft = (role: Role, draft: Draft) => setEdit(draftSize(draft) ? { role, draft, refusals: [] } : null)
  const read = useLookup(canRules && (panel || edit) ? ['identity', 'access', 'role', (panel?.role ?? edit!.role).id] : null,
    () => client.access('role', (panel?.role ?? edit!.role).id))
  const entity = read.data?.modules.flatMap((m) => m.entities).find((e) => e.record_type === recordType)
  const apply = (s: ReturnType<typeof scopeOf>) => { if (entity && panel) setDraft(panel.role, setScope(entity, draftFor(panel.role), s, actionOf(panel.t))) }
  const close = async () => { if (panel && await held.leave(apply, `${panel.role.label} › ${panel.t.label}`)) setPanel(null) }
  // The line just changed stays in view: the bar of unsaved changes comes up over the page's bottom.
  const root = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!edit || panel) return
    const id = requestAnimationFrame(() => {
      const row = root.current?.querySelector<HTMLElement>(`[data-role="${edit.role.id}"]`)
      const bar = root.current?.querySelector<HTMLElement>('[aria-label="Unsaved changes"]')
      if (!row) return
      row.style.scrollMarginBottom = `${(bar?.offsetHeight ?? 0) + 8}px`
      row.scrollIntoView?.({ block: 'nearest' })
    })
    return () => cancelAnimationFrame(id)
  }, [edit, panel])
  const save = async (reason: string) => {
    if (!edit || !read.data) return
    try {
      await client.changeRoleAccess(edit.role.id, { reason, base_version: read.data.version, ...toPatch(edit.draft) })
      setEdit(null)
    } catch (e) {
      const be = businessErrorOf(e)
      if (be?.code === 'role_access.refused') setEdit({ ...edit, refusals: (be.details.cells as AccessRefusal[]) ?? [] })
      throw e
    }
  }
  return (
    <QueryState q={holders} skeleton="h-64">{(h) => (
      <div ref={root} className="flex flex-col gap-3">
        <SidePanel open={!!panel && !!entity} title={panel ? `${panel.role.label} · ${panel.t.label}: which ${panel.t.parts.many}` : ''} onClose={() => { void close() }}
          panel={panel && entity && read.data && (
            <ScopePanel key={`${panel.role.id}|${panel.t.id}`} client={client} owner="role" ownerId={panel.role.id} entity={entity} type={type} action={actionOf(panel.t)}
              zones={read.data.zones} value={scopeOf(entity, draftFor(panel.role), actionOf(panel.t))} onState={held.onState} onClose={() => { void close() }}
              onApply={(s) => { apply(s); held.clear(); setPanel(null) }} />
          )}>
          <WorkflowOverview workflow={workflow} label={label} counts={counts} countsFailed={failed} keyLabel={(k) => h.labels.get(k) ?? k}
            who={Object.fromEntries(workflow.transitions.map((t) => [t.id, (t.key ? h.roles[t.key] ?? [] : []).map((r) => r.label)]))}
            below={canRules ? (t) => (t.system || !t.key ? null : (
              <WhichRecords t={t} roles={h.roles[t.key] ?? []} client={client} recordType={recordType} action={actionOf(t)} type={type} draftFor={draftFor} rolesPage={rolesPage}
                busy={edit?.role ?? null} onEdit={(role) => { held.clear(); setPanel({ role, t }) }} open={panel} />
            )) : undefined} />
        </SidePanel>
        <PersonSteps client={client} workflow={workflow} recordType={recordType} />
        {edit && read.data && (
          <ChangeBar changes={changeLines(read.data, keyIndex(read.data), edit.draft, types.data ?? [], edit.refusals).map((c) => ({ ...c, text: `${edit.role.label}: ${c.text}` }))}
            onDiscard={() => setEdit(null)} onSave={save} errorMessages={IDENTITY_ERRORS} />
        )}
      </div>
    )}</QueryState>
  )
}

interface RowProps {
  t: WorkflowTransition; client: IdentityClient; recordType: string; action: MoveAction; type: DataRuleType | undefined
  draftFor: (role: Role) => Draft; busy: Role | null; open: { role: Role; t: WorkflowTransition } | null; onEdit: (role: Role) => void; rolesPage: string
}

/** Under a step: which records each role that may take it may take it on. */
function WhichRecords({ roles, ...p }: RowProps & { roles: Role[] }) {
  const { t } = p
  if (!roles.length) return null
  return (
    <section aria-label={`Which ${t.parts.many}`} className="rounded-md border border-neutral-200 bg-white p-3" data-workflow-records>
      <h3 className="text-sm font-semibold text-neutral-900">Which {t.parts.many} may each role {t.parts.verb}?</h3>
      <Text size="sm" tone="secondary">{t.condition
        ? 'This step has criteria of its own, inside what the role may edit. They are the same as on the role’s Access tab.'
        : `Follows Edit: a role may ${t.parts.verb} the ${t.parts.many} it may edit. That is set on the role’s Access tab.`}</Text>
      <ul className="mt-2 divide-y divide-neutral-100">{roles.map((r) => <RoleLine key={r.id} role={r} {...p} />)}</ul>
    </section>
  )
}

/** The Access tab's word for the rows ("Own", "Same as Edit"), and what it comes to: here it stands with no legend. */
function rowWords(e: AccessEntity, s: ScopeState, action: ScopeAction, type: DataRuleType | undefined, { one, many, verb }: WorkflowTransition['parts']) {
  const inside = action === 'write' ? 'View' : 'Edit'
  const words = scopeWords(s, type, 'role', templates(type, yoursOf(e, action), action), inside)
  if (s.mode === 'same') return `${words}: every ${one} it may ${inside.toLowerCase()}`
  if (s.mode === 'none') return `${words}: it may not ${action === 'write' ? 'edit' : verb} any ${one}`
  if (s.mode === 'all') return `${words} ${many}`
  const plain = scopeWords(s, type, 'role', [], inside)
  return plain === words ? words : `${words}: ${plain}`
}

function RoleLine({ role, t, client, recordType, action, type, draftFor, busy, open, onEdit, rolesPage }: RowProps & { role: Role }) {
  const read = useLookup(['identity', 'access', 'role', role.id], () => client.access('role', role.id), { errors: 'inline' })
  const openRecord = useOpenRecord()
  const e = read.data?.modules.flatMap((m) => m.entities).find((x) => x.record_type === recordType)
  const own = !!t.condition && !!e && hasScope(e, action)
  const shown = own ? action : 'write'
  const words = e?.scope && hasScope(e, shown) ? rowWords(e, scopeOf(e, draftFor(role), shown), shown, type, t.parts) : null
  const mayEdit = own && !!read.data?.owner_active && !e.scope?.lock
  const other = busy && busy.id !== role.id ? `Save or discard the changes to ${busy.label} first.` : null
  const changed = own && draftSize(draftFor(role)) > 0
  const button = (
    <Button type="button" size="sm" variant="secondary" aria-expanded={open?.role.id === role.id && open.t.id === t.id} onClick={other ? undefined : () => onEdit(role)}
      aria-label={`Edit criteria: ${role.label}, ${t.label}`}><Pencil className="h-3.5 w-3.5" aria-hidden />Edit criteria</Button>
  )
  return (
    <li className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2 text-sm" data-role={role.id}>
      <span className="font-medium text-neutral-900">{role.label}</span>
      <span className="min-w-0 flex-1 basis-40 break-words text-neutral-700">
        {read.isPending ? '…' : read.isError ? 'Could not be read. Reload the page to try again.' : words ?? 'Not shown to you'}{changed && <span className="text-warning-800"> (not saved yet)</span>}
      </span>
      {mayEdit ? (other ? <DisabledReason reason={other}>{button}</DisabledReason> : button)
        : !t.condition && e?.scope && (
          <Button type="button" size="sm" variant="secondary" onClick={() => openRecord(rolesPage, role.id, 'access', client.roles.basePath)}
            aria-label={`Open the Access tab of ${role.label}`}>Open its Access tab</Button>
        )}
    </li>
  )
}

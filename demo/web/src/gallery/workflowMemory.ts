// The back end of the gallery's WorkflowAdmin sample: two made-up roles and which contacts each may archive, with the
// identity service's answers for exactly the routes that page uses. One change raises the role's version.
import type { AccessKeyCell, AccessRead, DataRuleType, IdentityClient, PermissionGroup, RecordsOf, RoleAccessChange, RuleFieldInfo, WorkflowMeta } from '@uniops/base-ui'

const TYPE = 'gallery.contact'
const EDIT = 'gallery.contacts.edit', ARCHIVE = 'gallery.contacts.archive'
const ROLES = [{ id: 1, label: 'Contacts editor', active: true }, { id: 2, label: 'Team lead', active: true }]

const PEOPLE = [{ id: 11, login: 'priya', display_name: 'Priya Shah' }, { id: 12, login: 'sam', display_name: 'Sam Lee' }]

type Cell = NonNullable<NonNullable<AccessRead['modules'][number]['entities'][number]['scope']>['actions']>['write']

export function workflowMemory(flow: WorkflowMeta, fields: RuleFieldInfo[]): { workflow: WorkflowMeta; client: IdentityClient; recordType: string; records: RecordsOf } {
  // Archive has a key and criteria of its own; Activate goes with editing.
  const workflow: WorkflowMeta = { ...flow, transitions: flow.transitions.map((t) => ({ ...t, key: t.id === 'archive' ? ARCHIVE : EDIT, condition: t.id === 'archive' })) }
  const move = `move:${workflow.name}.archive` as const
  const yours = { all: true, conditions: [] }
  let n = 1
  const block = (mode: 'all' | 'conditions' | 'none', condition: unknown) => ({ id: n++, mode, condition, label: null, created_at: '2026-12-01T14:00:00Z',
    created_by_name: 'Dana Clarke', revoked_at: null, revoked_by_name: null })
  const cells = new Map<number, { version: number; write: Cell; move: Cell }>([
    [1, { version: 1, write: { mode: 'same', blocks: [], yours }, move: { mode: 'conditions', yours,
      blocks: [block('conditions', { field: 'owner_id', op: 'eq', value: { var: 'me.user_id' } })] } as Cell }],
    [2, { version: 1, write: { mode: 'same', blocks: [], yours }, move: { mode: 'same', blocks: [], yours } }],
  ])
  const read = (id: number): AccessRead => {
    const cell = (key: string, key_label: string) => ({ key, key_label, given: true, parent: null, lock: null })
    const own = cells.get(id)!, edit = cell(EDIT, 'Edit contacts')
    return {
      owner: 'role', owner_id: id, owner_label: ROLES.find((r) => r.id === id)!.label, owner_key: `gallery_${id}`, owner_active: true, version: own.version,
      zone: null, is_default: false, zones: [], scopes_shown: true, unknown: [], locks: { keys: null, zone: null, default: null },
      modules: [{ name: 'contacts', label: 'Contacts', system: false, more: [], entities: [{ record_type: TYPE, label: 'Contact', children: [],
        cells: { view: cell('gallery.contacts.read', 'View contacts'), create: edit, edit, delete: null, export: null },
        scope: { mode: 'all', blocks: [], lock: null, yours, actions: { write: own.write, [move]: own.move },
          moves: [{ action: move, label: 'Archive', verb: 'archive', key: ARCHIVE, key_label: 'Archive contacts' }] } }] }],
    } as AccessRead
  }
  // Two people: one holds Team lead, one may only see. What each holds, with where it comes from, as the service says it.
  const person = (id: number): AccessRead => {
    const lead = id === 12, base = read(2), m = base.modules[0], e = m.entities[0], own = cells.get(2)!
    const via = { kind: 'role' as const, role_label: lead ? 'Team lead' : 'Contacts reader', role_zone: null, counts_here: true }
    const cell = (c: AccessKeyCell, given: boolean) => ({ ...c, given, sources: given ? [via] : [] })
    const view = cell(e.cells.view!, true), edit = cell(e.cells.edit!, lead)
    return { ...base, owner: 'user', owner_id: id, owner_label: PEOPLE.find((p) => p.id === id)!.display_name, modules: [{ ...m,
      more: [{ ...cell({ key: ARCHIVE, key_label: 'Archive contacts', given: lead, parent: null, lock: null }, lead), depth: 0 }],
      entities: [{ ...e, cells: { view, create: edit, edit, delete: null, export: null },
        scope: { ...e.scope!, blocks: [block('all', null)], sources: [{ ...via, blocks: [block('all', null)] }],
          actions: { write: { ...own.write, sources: lead ? [{ ...via, blocks: [] }] : [] }, [move]: { ...own.move, sources: lead ? [{ ...via, blocks: own.move!.blocks }] : [] } } } }] }] } as AccessRead
  }
  const client = {
    users: { basePath: '/gallery/users', list: async (q: { search?: string }) => {
      const items = PEOPLE.filter((p) => p.display_name.toLowerCase().includes((q.search ?? '').toLowerCase()))
      return { items, total: items.length }
    } },
    roles: { basePath: '/gallery/roles', list: async () => ({ items: ROLES, total: ROLES.length }) },
    permissionTree: async () => [{ name: 'contacts', label: 'Contacts', permissions: [
      { key: EDIT, label: 'Edit contacts', children: [] }, { key: ARCHIVE, label: 'Archive contacts', children: [] }] }] as unknown as PermissionGroup[],
    rolePermissions: async () => ({ keys: [EDIT, ARCHIVE] }),
    dataRuleTypes: async (): Promise<DataRuleType[]> => [{ key: TYPE, label: 'Contact', module: 'contacts', actions: [], fields }],
    holders: async () => [],
    previewDataCell: async (_o: string, _i: number, _t: string, mode: string, condition: unknown) =>
      ({ rows: mode === 'none' ? 0 : condition ? JSON.stringify(condition).length % 23 : 40, of: 40 }),
    access: async (o: string, id: number) => (o === 'user' ? person(id) : read(id)),
    changeRoleAccess: async (id: number, b: RoleAccessChange) => {
      const own = cells.get(id)!
      for (const s of b.scopes ?? []) {
        if (s.action === move) own.move = { mode: s.mode, yours, blocks: s.mode === 'same' ? [] : [block(s.mode, s.condition ?? null)] } as Cell
      }
      own.version += 1
      return read(id)
    },
  } as unknown as IdentityClient
  const records: RecordsOf = { page: '/gallery/contacts', client: { basePath: '/gallery/contacts', list: async () => ({ items: [], total: 40,
    groups: [{ key: ['lead'], count: 12 }, { key: ['active'], count: 28 }] }) } }
  return { workflow, client, recordType: TYPE, records }
}

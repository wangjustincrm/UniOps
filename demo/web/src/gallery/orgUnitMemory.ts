// The gallery's organization units, beside identityMemory.ts (which owns the people, roles and keys and passes them in):
// North › Toronto, and East. North gives Clerk to everyone below it; Dana is in Toronto, you in East. The rules are the
// identity service's: R1 (not your own unit), R7 (a unit's role), R8 (a membership), R9 (a move), the archive guard.
import type { OrgUnitMemberGrant, OrgUnitRoleGrant, RoleRead, UserRead } from '@uniops/base-ui'

export interface OrgUnitDeps {
  AT: string
  users: UserRead[]
  roles: RoleRead[]
  roleKeys: Map<number, string[]>
  refused: (code: string, message: string, details?: Record<string, unknown>) => Error
  notHeld: (keys: string[]) => string[]
  notHere: () => never
}

export function orgUnitMemory({ AT, users, roles, roleKeys, refused, notHeld, notHere }: OrgUnitDeps) {
  type Unit = { id: number; parent_id: number | null; code: string; name: string; active: boolean; version: number }
  const units: Unit[] = [
    { id: 1, parent_id: null, code: 'NORTH', name: 'North', active: true, version: 1 },
    { id: 2, parent_id: 1, code: 'TOR', name: 'Toronto', active: true, version: 1 },
    { id: 3, parent_id: null, code: 'EAST', name: 'East', active: true, version: 1 },
  ]
  const grantStamp = { granted_at: AT, granted_by_name: 'SYSTEM', revoked_at: null as string | null, revoked_by_name: null as string | null }
  const members: { id: number; unit: number; user: number; manager?: boolean; granted_at: string; granted_by_name: string; revoked_at: string | null; revoked_by_name: string | null }[] = [
    { id: 1, unit: 2, user: 2, ...grantStamp }, { id: 2, unit: 3, user: 1, ...grantStamp },
  ]
  const unitRoleRows: (OrgUnitRoleGrant & { unit: number })[] = [
    { id: 1, unit: 1, role_id: 2, role_key: 'clerk', role_label: 'Clerk', role_active: true, role_zone: 'intranet', ...grantStamp },
  ]
  /** The unit and the units above it, top first. */
  const lineOf = (id: number): Unit[] => {
    const u = units.find((x) => x.id === id)!
    return u.parent_id === null ? [u] : [...lineOf(u.parent_id), u]
  }
  const pathOf = (id: number) => lineOf(id).map((u) => ({ id: u.id, name: u.name }))
  const unitRoles = (id: number) => lineOf(id).every((u) => u.active)
    ? unitRoleRows.filter((r) => !r.revoked_at && lineOf(id).some((u) => u.id === r.unit)) : []
  const unitsOf = (user: number) => members.filter((m) => m.user === user && !m.revoked_at).map((m) => units.find((u) => u.id === m.unit)!)
  const keysOf = (rows: { role_id: number }[]) => [...new Set(rows.flatMap((r) => roleKeys.get(r.role_id) ?? []))]
  const below = (id: number): number[] => [id, ...units.filter((u) => u.parent_id === id).flatMap((u) => below(u.id))]
  const node = (u: Unit) => ({ id: u.id, parent_id: u.parent_id, depth: lineOf(u.id).length - 1, version: u.version, kind: 'unit', name: u.name,
    code: u.code, active: u.active, child_count: units.filter((x) => x.parent_id === u.id).length })
  const memberRow = (m: (typeof members)[number]): OrgUnitMemberGrant => {
    const [u, p] = [units.find((x) => x.id === m.unit)!, users.find((x) => x.id === m.user)!]
    return { id: m.id, org_unit_id: u.id, org_unit_code: u.code, org_unit_name: u.name, org_unit_path: lineOf(u.id).map((x) => x.name).join(' › '),
      org_unit_active: u.active, user_id: p.id, user_login: p.login, user_name: p.display_name, user_active: p.active, manager: !!m.manager,
      granted_at: m.granted_at, granted_by_name: m.granted_by_name, revoked_at: m.revoked_at, revoked_by_name: m.revoked_by_name }
  }
  const unitMembers = (id: number) => {
    const rows = members.filter((m) => m.unit === id).toReversed().map(memberRow)
    return { org_unit_id: id, org_unit_active: units.find((u) => u.id === id)!.active, live: rows.filter((r) => !r.revoked_at), history: rows }
  }
  const userUnits = (id: number) => {
    const rows = members.filter((m) => m.user === id).toReversed().map(memberRow)
    return { user_id: id, live: rows.filter((r) => !r.revoked_at), history: rows }
  }
  const rolesOfUnit = (id: number) => {
    const rows = unitRoleRows.filter((r) => r.unit === id).toReversed() as OrgUnitRoleGrant[]
    const inherited = unitRoleRows.filter((r) => !r.revoked_at && r.unit !== id && lineOf(id).some((u) => u.id === r.unit))
      .map((r) => ({ org_unit_id: r.unit, org_unit_name: units.find((u) => u.id === r.unit)!.name, role_id: r.role_id, role_label: r.role_label, role_zone: r.role_zone }))
    return { org_unit_id: id, org_unit_active: units.find((u) => u.id === id)!.active, live: rows.filter((r) => !r.revoked_at), history: rows, inherited }
  }
  /** R8: who changes a membership holds every key it gives (the roles of the unit and of the units above it). */
  function mayChangeMember(unit: number, user: number) {
    if (user === 1) throw refused('org_unit.self', 'you cannot change your own organization units')
    const missing = notHeld(keysOf(unitRoles(unit)))
    if (missing.length) throw refused('org_unit_member.escalation', 'you do not hold every permission this unit gives', { keys: missing })
  }
  /** R7: who gives a unit a role, or takes it away, holds every key of the role. */
  function mayChangeUnitRole(roleId: number) {
    const missing = notHeld(roleKeys.get(roleId) ?? [])
    if (missing.length) throw refused('org_unit_role.escalation', 'you do not hold every permission of this role', { keys: missing })
  }
  /** R1 and R9 for a move: not your own unit; the roles that come or go with the new place are all held. */
  function mayMove(id: number, parent: number | null) {
    if (members.some((m) => m.user === 1 && !m.revoked_at && below(id).includes(m.unit))) throw refused('org_unit.self', 'you cannot change your own organization units')
    const before = new Set(lineOf(id).filter((u) => u.id !== id).flatMap((u) => unitRoleRows.filter((r) => r.unit === u.id && !r.revoked_at).map((r) => r.role_id)))
    const after = new Set(parent === null ? [] : unitRoles(parent).map((r) => r.role_id))
    const missing = notHeld(keysOf([...before].filter((r) => !after.has(r)).concat([...after].filter((r) => !before.has(r))).map((role_id) => ({ role_id }))))
    if (missing.length) throw refused('org_unit.move_escalation', 'you do not hold every permission the move gives or takes', { keys: missing })
  }
  function treeGet(p: string, query: URLSearchParams): unknown {
    if (p === 'rules') return { kinds: { unit: ['', 'unit'] }, kind_order: ['unit'], coded: { unit: null }, reviewable: false }
    if (p === 'children') {
      const parent = query.get('parent')
      return units.filter((u) => u.parent_id === (parent === null ? null : Number(parent))).map(node)
    }
    if (p === 'search') {
      const q = (query.get('q') ?? '').toLowerCase()
      return units.filter((u) => `${u.code} ${u.name}`.toLowerCase().includes(q)).map((u) => ({ ...node(u), path: pathOf(u.id) }))
    }
    if (p === 'paths') return Object.fromEntries((query.get('ids') ?? '').split(',').filter(Boolean).map((i) => [i, pathOf(Number(i))]))
    return notHere()
  }
  function orgUnitPost(path: string, body: unknown): unknown {
    const join = path.match(/^\/identity\/users\/(\d+)\/org-units(?:\/(\d+)\/revoke)?$/)
    if (join) {
      const user = Number(join[1])
      if (join[2] === undefined) orgUnitPost(`/identity/org-units/${(body as { org_unit_id: number }).org_unit_id}/members`, { user_id: user })
      else orgUnitPost(`/identity/org-units/${members.find((x) => x.id === Number(join[2]))!.unit}/members/${join[2]}/revoke`, {})
      return userUnits(user)
    }
    const m = path.match(/^\/identity\/org-units(?:\/(\d+)\/(\w+)(?:\/(\d+)\/revoke)?)?$/)
    if (!m) return undefined
    const [, idText, verb, grantId] = m
    if (idText === undefined) {
      const b = body as { parent_id: number | null; name: string; code?: string | null }
      const code = (b.code ?? '').trim().toUpperCase()
      if (!code) throw refused('tree.code_required', 'a code is required')
      if (units.some((u) => u.code === code)) throw refused('tree.duplicate', 'this code is taken')
      const u = { id: units.length + 1, parent_id: b.parent_id, code, name: b.name, active: true, version: 1 }
      units.push(u)
      return node(u)
    }
    const id = Number(idText)
    const unit = units.find((u) => u.id === id)!
    if (verb === 'members' && grantId === undefined) {
      const user = (body as { user_id: number }).user_id
      if (!unit.active) throw refused('org_unit.archived', 'this unit is archived')
      if (members.some((x) => x.unit === id && x.user === user && !x.revoked_at)) throw refused('org_unit_member.held', 'already a member')
      mayChangeMember(id, user)
      members.push({ id: members.length + 1, unit: id, user, ...grantStamp, granted_by_name: 'You (gallery)' })
      return unitMembers(id)
    }
    if (verb === 'members') {
      const g = members.find((x) => x.id === Number(grantId))!
      mayChangeMember(g.unit, g.user)
      Object.assign(g, { revoked_at: AT, revoked_by_name: 'You (gallery)' })
      return unitMembers(id)
    }
    if (verb === 'roles' && grantId === undefined) {
      const role = roles.find((r) => r.id === (body as { role_id: number }).role_id)!
      if (unitRoleRows.some((r) => r.unit === id && r.role_id === role.id && !r.revoked_at)) throw refused('org_unit_role.held', 'the unit has this role')
      mayChangeUnitRole(role.id)
      unitRoleRows.push({ id: unitRoleRows.length + 1, unit: id, role_id: role.id, role_key: role.key, role_label: role.label, role_active: true,
        role_zone: role.zone, ...grantStamp, granted_by_name: 'You (gallery)' })
      return rolesOfUnit(id)
    }
    if (verb === 'roles') {
      const g = unitRoleRows.find((x) => x.id === Number(grantId))!
      mayChangeUnitRole(g.role_id)
      Object.assign(g, { revoked_at: AT, revoked_by_name: 'You (gallery)' })
      return rolesOfUnit(id)
    }
    if (verb === 'move') {
      const parent = (body as { parent_id: number | null }).parent_id
      mayMove(id, parent)
      Object.assign(unit, { parent_id: parent, version: unit.version + 1 })
      return node(unit)
    }
    if (verb === 'deactivate' || verb === 'activate') {
      if (members.some((x) => x.user === 1 && !x.revoked_at && below(id).includes(x.unit))) throw refused('org_unit.self', 'you cannot change your own organization units')
      const missing = notHeld(keysOf(unitRoles(id)))
      if (members.some((x) => !x.revoked_at && below(id).includes(x.unit)) && missing.length) {
        throw refused('org_unit.archive_escalation', 'you do not hold every permission this unit gives its members', { keys: missing })
      }
      Object.assign(unit, { active: verb === 'activate', version: unit.version + 1 })
      return node(unit)
    }
    return notHere()
  }
  function orgUnitPut(path: string, body: unknown): unknown {
    // A member made the unit's manager, or no longer (no rule names the managers here, so nothing else is checked).
    const mgr = path.match(/^\/identity\/org-units\/(\d+)\/members\/(\d+)\/manager$/)
    if (mgr) {
      const row = members.find((x) => x.id === Number(mgr[2]) && x.unit === Number(mgr[1]) && !x.revoked_at)
      if (!row) throw refused('org_unit_member.revoked', 'this membership is already ended')
      if (row.user === 1) throw refused('org_unit.self', 'not your own units')
      row.manager = (body as { manager: boolean }).manager
      return unitMembers(row.unit)
    }
    const m = path.match(/^\/identity\/org-units\/(\d+)$/)
    if (!m) return notHere()
    const unit = units.find((u) => u.id === Number(m[1]))!
    const b = body as { name?: string; code?: string | null }
    if (b.code !== undefined && b.code !== unit.code) throw refused('tree.code_fixed', 'the code is fixed')
    Object.assign(unit, { name: b.name ?? unit.name, version: unit.version + 1 })
    return node(unit)
  }
  return { units, unitsOf, unitRoles, treeGet, orgUnitPost, orgUnitPut, unitMembers, rolesOfUnit, userUnits }
}

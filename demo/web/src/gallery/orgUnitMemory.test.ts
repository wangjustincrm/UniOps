import { expect, it } from 'vitest'
import { galleryIdentity as c } from './identityMemory'

// The gallery's units follow the identity service's rules: a refusal and an admission for each.
const code = (p: Promise<unknown>) => p.then(() => 'ok', (e: { body: { error: { code: string } } }) => e.body.error.code)

it('a unit gives its roles, and the roles of the units above it, to its members', async () => {
  const dana = await c.userPermissions(2)
  const shop = dana.keys.find((k) => k.key === 'shop.operate')!
  expect(shop.sources).toContainEqual(expect.objectContaining({ kind: 'org_unit', org_unit_name: 'North', role_label: 'Clerk' }))
  expect((await c.orgUnitRoles(2)).inherited).toEqual([expect.objectContaining({ org_unit_name: 'North', role_label: 'Clerk' })])
  expect((await c.userOrgUnits(2)).live[0].org_unit_path).toBe('North › Toronto')
})

it('memberships: not your own (R1), only with every key the unit gives (R8)', async () => {
  expect(await code(c.joinOrgUnit(1, 1))).toBe('org_unit.self')
  expect(await code(c.addOrgUnitRole(3, 3))).toBe('org_unit_role.escalation')  // R7: Auditor's books.close is not yours
  expect(await code(c.addOrgUnitMember(1, 3))).toBe('ok')                        // Sam into North: Clerk's keys are yours
  const sam = await c.userOrgUnits(3)
  expect(await code(c.leaveOrgUnit(3, sam.live[0].id))).toBe('ok')
})

it('a unit is moved only when not your own (R1), and with what the move gives or takes held (R9)', async () => {
  expect(await code(c.orgUnits.move(3, 1))).toBe('org_unit.self')               // East is your own unit
  expect(await code(c.orgUnits.move(2, null))).toBe('ok')                        // you hold Clerk's keys
  expect(await code(c.orgUnits.move(2, 1))).toBe('ok')
})

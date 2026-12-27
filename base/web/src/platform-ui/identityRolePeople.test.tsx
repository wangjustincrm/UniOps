import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { describe, expect, it, vi } from 'vitest'
import { NoticeScope, PermissionProvider, type IdentityClient } from './index'
import { RolePeopleTab, heldHow } from './identity/RolePeopleTab'
import { AccessExport } from './identity/RolesPage'
import { pickSuggestion } from './testing'

// A role's People (security review #6): who holds it and how, several people given it or taken off it at once, each
// refusal said with its person. Every refusal has its admission beside it.

const person = (id: number, display_name: string) => ({ id, user_id: `u-${id}`, display_name, login: display_name.toLowerCase(), active: true })
const holder = (id: number, name: string, direct: boolean, via: { org_unit_id: number; org_unit_name: string; member_of: string | null }[] = []) =>
  ({ id, login: name.toLowerCase(), display_name: name, active: true, direct, via })

function stub(over: Record<string, unknown> = {}): IdentityClient {
  return {
    users: { list: async () => ({ items: [person(1, 'Ava'), person(2, 'Nia'), person(3, 'Tom'), person(4, 'Kim')], total: 4 }) },
    holders: async () => [holder(1, 'Ava', true), holder(3, 'Tom', false, [{ org_unit_id: 7, org_unit_name: 'Lab', member_of: null }])],
    addRolePeople: vi.fn(async (role_id: number, ids: number[]) => ({ role_id,
      results: ids.map((user_id) => (user_id === 4 ? { user_id, status: 'refused', code: 'user_role.escalation', message: 'It gives keys you do not hold.' }
        : { user_id, status: 'done', code: null, message: null })),
      counts: { done: ids.filter((i) => i !== 4).length, refused: ids.filter((i) => i === 4).length } })),
    removeRolePeople: vi.fn(async (role_id: number, ids: number[]) => ({ role_id, results: ids.map((user_id) => ({ user_id, status: 'done', code: null, message: null })),
      counts: { done: ids.length, refused: 0 } })),
    ...over,
  } as unknown as IdentityClient
}

function wrap(ui: React.ReactNode, can: (k: string) => boolean = () => true) {
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <PermissionProvider can={can}><NoticeScope>{ui}</NoticeScope></PermissionProvider>
  </QueryClientProvider>)
}

describe('RolePeopleTab', () => {
  it('says how each holds the role; only a direct grant can be chosen to take off', async () => {
    wrap(<RolePeopleTab client={stub()} roleId={5} />)
    const table = await screen.findByRole('table', { name: 'People' })
    expect(within(table).getByText('Given directly')).toBeInTheDocument()
    expect(within(table).getByText('Through Lab')).toBeInTheDocument()
    expect(within(table).getByRole('checkbox', { name: 'Choose Ava' })).toBeInTheDocument()
    expect(within(table).queryByRole('checkbox', { name: 'Choose Tom' })).toBeNull()
    expect(heldHow(holder(9, 'X', true, [{ org_unit_id: 1, org_unit_name: 'North', member_of: 'Toronto' }])))
      .toBe('Given directly · Through North (as a member of Toronto)')
  })

  it('takes the chosen people off the role (nothing chosen: unavailable)', async () => {
    const client = stub()
    wrap(<RolePeopleTab client={client} roleId={5} />)
    await screen.findByRole('table', { name: 'People' })
    expect(screen.getByRole('button', { name: /Take off the role/ })).toHaveAttribute('aria-disabled', 'true')
    fireEvent.click(screen.getByRole('checkbox', { name: 'Choose Ava' }))
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Take off the role (1)' })) })
    expect(client.removeRolePeople).toHaveBeenCalledWith(5, [1])
    expect(await screen.findByText('1 taken off the role')).toBeInTheDocument()
  })

  it('gives several people the role and names each one refused with why', async () => {
    const client = stub()
    wrap(<RolePeopleTab client={client} roleId={5} />)
    await screen.findByRole('table', { name: 'People' })
    expect(screen.getByRole('button', { name: /^Give the role/ })).toHaveAttribute('aria-disabled', 'true')
    await pickSuggestion(screen.getByRole('combobox', { name: 'Person to give the role' }), 'Nia', /Nia/)
    await pickSuggestion(screen.getByRole('combobox', { name: 'Person to give the role' }), 'Kim', /Kim/)
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Give the role (2)' })) })
    expect(client.addRolePeople).toHaveBeenCalledWith(5, [2, 4])
    expect(await screen.findByText('1 given the role · 1 not (Kim: It gives keys you do not hold.)')).toBeInTheDocument()
  })

  it('without identity.users.roles the buttons are not offered', async () => {
    wrap(<RolePeopleTab client={stub()} roleId={5} />, (k) => k !== 'identity.users.roles')
    await screen.findByRole('table', { name: 'People' })
    expect(screen.queryByRole('button', { name: /Take off the role/ })).toBeNull()
    expect(screen.queryByRole('button', { name: /^Give the role/ })).toBeNull()
  })
})

describe('AccessExport', () => {
  it('downloads everyone\'s access with both read keys', async () => {
    const client = stub({ downloadAccess: vi.fn(async () => {}) })
    wrap(<AccessExport client={client} />)
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: /Export everyone's access/ })) })
    expect(client.downloadAccess).toHaveBeenCalledTimes(1)
  })

  it('is not offered without identity.users.read or identity.roles.read', () => {
    for (const missing of ['identity.users.read', 'identity.roles.read']) {
      wrap(<AccessExport client={stub()} />, (k) => k !== missing)
      expect(screen.queryByRole('button', { name: /Export everyone's access/ })).toBeNull()
    }
  })
})

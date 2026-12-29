import { act, fireEvent, render, renderHook, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { NoticeScope, PermissionProvider, type IdentityClient, type PersonSignInCode, type SignInCodeMode, type UserRead } from './index'
import { useAskMeForCode } from './identity/AskMeForCode'
import { SignInCodeModeSection } from './identity/SignInCodeModeSection'
import { codeNote, NO_ADDRESS, SignInCodeSection } from './identity/SignInCodeSection'
import { userEditFields } from './identity/UsersPage'

// Who is asked for the e-mailed sign-in code, on screen: the company's setting (the provider page), a person's flag
// (their Sign-in tab), your own (the person menu), and the address that must not go. Every refusal beside its admission.

const REX = { id: 7, display_name: 'Rex Reader' }
const PERSON: PersonSignInCode = { user_id: 7, ask: false, asked: false, mode: 'per_user', server_allows: true, has_email: true }
const MODE: SignInCodeMode = { mode: 'everyone', server_allows: true, effective: 'everyone' }

function wrap(ui: ReactNode, can: (k: string) => boolean = () => true) {
  return render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <PermissionProvider can={can}><NoticeScope>{ui}</NoticeScope></PermissionProvider>
  </QueryClientProvider>)
}

async function reason(text: string) {
  const dialog = await screen.findByRole('dialog')
  expect(within(dialog).getAllByRole('button').at(-1)!).toHaveAttribute('aria-disabled', 'true')  // deny: say why
  fireEvent.change(within(dialog).getByRole('textbox'), { target: { value: text } })
  await act(async () => { fireEvent.click(within(dialog).getAllByRole('button').at(-1)!) })
}

function personClient(start: Partial<PersonSignInCode> = {}) {
  let state: PersonSignInCode = { ...PERSON, ...start }
  return {
    personSignInCode: vi.fn(async () => state),
    setPersonSignInCode: vi.fn(async (_id: number, ask: boolean) => { state = { ...state, ask, asked: ask }; return state }),
    signOutEverywhere: vi.fn(async () => ({ user_id: 7, live: [], signed_out: [] })),
  } as unknown as IdentityClient
}

describe("a person's sign-in code", () => {
  it('says why the flag counts or not', () => {
    expect(codeNote({ ...PERSON, server_allows: false })).toMatch(/off on this server/)
    expect(codeNote({ ...PERSON, mode: 'off' })).toMatch(/company setting is off/)
    expect(codeNote({ ...PERSON, mode: 'everyone' })).toMatch(/Everyone is asked anyway/)
    expect(codeNote({ ...PERSON, ask: true })).toMatch(/Asked for a code/)
  })

  it('turns it on through a reason, then offers to end the open sessions', async () => {
    const client = personClient()
    wrap(<SignInCodeSection client={client} user={REX} own={false} sessions />)
    fireEvent.click(await screen.findByRole('button', { name: 'Ask for a sign-in code' }))
    await reason('lost phone')
    expect(client.setPersonSignInCode).toHaveBeenCalledWith(7, true, 'lost phone')
    expect(await screen.findByText(/Sessions already open go on without a code/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Sign out everywhere' }))
    await reason('lost phone')
    expect(client.signOutEverywhere).toHaveBeenCalledWith(7, 'lost phone')
  })

  it('warns before saving ON without an address, and while it is on without one', async () => {
    wrap(<SignInCodeSection client={personClient({ has_email: false })} user={REX} own={false} sessions={false} />)
    fireEvent.click(await screen.findByRole('button', { name: 'Ask for a sign-in code' }))
    expect(within(await screen.findByRole('dialog')).getByText(new RegExp(NO_ADDRESS.slice(0, 40)))).toBeInTheDocument()
  })

  it('shows the missing address as an alert when it is on', async () => {
    wrap(<SignInCodeSection client={personClient({ ask: true, has_email: false })} user={REX} own={false} sessions={false} />)
    expect(await screen.findByRole('alert')).toHaveTextContent(NO_ADDRESS)
  })

  it('never offers OFF on your own record; another administrator may', async () => {
    wrap(<SignInCodeSection client={personClient({ ask: true })} user={REX} own sessions={false} />)
    await waitFor(() => expect(screen.getByRole('button', { name: /Stop asking/ })).toHaveAttribute('aria-disabled', 'true'))  // deny
    expect(screen.getByText(/another administrator has to/)).toBeInTheDocument()
  })

  it('needs identity.users.manage to change it', async () => {
    wrap(<SignInCodeSection client={personClient()} user={REX} own={false} sessions={false} />, (k) => k !== 'identity.users.manage')
    expect(await screen.findByText(/Ask for a sign-in code: off/)).toBeInTheDocument()  // admit: read
    expect(screen.queryByRole('button', { name: 'Ask for a sign-in code' })).toBeNull()  // deny: change
  })
})

describe("the company's sign-in code setting", () => {
  function modeClient(start: Partial<SignInCodeMode> = {}) {
    let state: SignInCodeMode = { ...MODE, ...start }
    return {
      signInCodeMode: vi.fn(async () => state),
      setSignInCodeMode: vi.fn(async (mode: SignInCodeMode['mode']) => { state = { ...state, mode, effective: mode }; return state }),
    } as unknown as IdentityClient
  }

  it('changes it with its own key and a reason', async () => {
    const client = modeClient()
    wrap(<SignInCodeModeSection client={client} />)
    const change = await screen.findByRole('button', { name: 'Change' })
    expect(change).toHaveAttribute('aria-disabled', 'true')  // deny: nothing else chosen yet
    fireEvent.click(screen.getByRole('combobox', { name: 'Who is asked for a sign-in code' }))
    fireEvent.click(await screen.findByRole('option', { name: 'Only the people chosen' }))
    fireEvent.click(screen.getByRole('button', { name: 'Change' }))
    await reason('only the admins for now')
    expect(client.setSignInCodeMode).toHaveBeenCalledWith('per_user', 'only the admins for now')
  })

  it('without the key it is shown, not offered; with the server off it says nobody is asked', async () => {
    wrap(<SignInCodeModeSection client={modeClient({ server_allows: false, effective: 'off' })} />,
      (k) => k !== 'identity.provider.sign_in_code')
    expect(await screen.findByText(/off on this server: nobody is asked/)).toBeInTheDocument()
    expect(screen.getByText('Nobody')).toBeInTheDocument()  // what counts
    expect(screen.queryByRole('combobox', { name: 'Who is asked for a sign-in code' })).toBeNull()  // deny
  })
})

describe('your own: Ask me for a sign-in code', () => {
  const hook = (mine: Partial<PersonSignInCode>, enabled = true) => {
    const client = { mySignInCode: vi.fn(async () => ({ ...PERSON, ...mine })) } as unknown as IdentityClient
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    return renderHook(() => useAskMeForCode(client, enabled), {
      wrapper: ({ children }) => <QueryClientProvider client={qc}>{children}</QueryClientProvider> })
  }

  it('is offered only to the people chosen, with an address, not asked yet', async () => {
    const ok = hook({})
    await waitFor(() => expect(ok.result.current.action?.label).toBe('Ask me for a sign-in code'))  // admit
    for (const no of [{ mode: 'everyone' as const }, { has_email: false }, { ask: true }, { server_allows: false }]) {
      const r = hook(no)
      await new Promise((res) => setTimeout(res, 20))
      expect(r.result.current.action, JSON.stringify(no)).toBeNull()  // deny
    }
    const loginAs = hook({}, false)
    await new Promise((res) => setTimeout(res, 20))
    expect(loginAs.result.current.action).toBeNull()  // deny: during a Login-as
  })
})

describe('the address of a person asked for a code', () => {
  const hint = (effective: SignInCodeMode['effective'] | undefined, row: Partial<UserRead>, email: string) => {
    const f = userEditFields(effective)({ id: 7, ask_sign_in_code: false, ...row } as UserRead).find((x) => x.name === 'email')!
    return typeof f.hint === 'function' ? f.hint({ email }) : f.hint
  }
  it('warns before saving when clearing it would keep them out', () => {
    expect(hint('per_user', { ask_sign_in_code: true }, '')).toMatch(/cannot sign in/)  // their flag
    expect(hint('everyone', {}, '')).toMatch(/cannot sign in/)  // everyone asked
    expect(hint(undefined, { ask_sign_in_code: true }, '')).toMatch(/cannot sign in/)  // the setting unknown here
    expect(hint('per_user', { ask_sign_in_code: true }, 'rex@demo.test')).toBe('')  // an address: nothing to say
    expect(hint('per_user', {}, '')).toBe('')  // not asked
    expect(hint('off', { ask_sign_in_code: true }, '')).toBe('')  // nobody asked
  })
})

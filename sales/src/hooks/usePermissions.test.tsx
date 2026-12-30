// Logged out, the layout redirects to the Portal login; asking epms-api for
// the permissions then would only be a 403 in the console (P1).
import { afterEach, describe, expect, it, vi } from 'vitest'
import { renderHook, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { epmsApi } from '@/lib/api'
import { usePermissions } from './usePermissions'

function wrapper({ children }: { children: ReactNode }) {
  return <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{children}</QueryClientProvider>
}

afterEach(() => {
  localStorage.clear()
  vi.restoreAllMocks()
})

describe('usePermissions', () => {
  it('does not ask without a session', async () => {
    const get = vi.spyOn(epmsApi, 'get').mockResolvedValue({ permissions: {}, roles: [] })
    const { result } = renderHook(() => usePermissions(), { wrapper })
    await new Promise((r) => setTimeout(r, 20))
    expect(get).not.toHaveBeenCalled()
    expect(result.current.can('sales.read')).toBe(false)
  })

  it('asks once a session is stored (the positive half)', async () => {
    localStorage.setItem('sales-auth', JSON.stringify({ state: { token: 't', user: { role: 'requester' } } }))
    const get = vi.spyOn(epmsApi, 'get').mockResolvedValue({ permissions: { 'sales.read': true }, roles: ['requester'] })
    const { result } = renderHook(() => usePermissions(), { wrapper })
    await waitFor(() => expect(result.current.can('sales.read')).toBe(true))
    expect(get).toHaveBeenCalledWith('/api/v1/config/me/permissions')
  })

  it('a child key counts only with sales.read, as the server decides (design F0.2)', async () => {
    localStorage.setItem('sales-auth', JSON.stringify({ state: { token: 't', user: { role: 'finance' } } }))
    vi.spyOn(epmsApi, 'get').mockResolvedValue({ permissions: { 'sales.settle': true }, roles: ['finance'] })
    const { result } = renderHook(() => usePermissions(), { wrapper })
    await waitFor(() => expect(result.current.data).toBeDefined())
    expect(result.current.can('sales.settle')).toBe(false)
    expect(result.current.canAny(['sales.read', 'sales.settle'])).toBe(false)
  })

  it('the clerk\'s narrow key counts through the operator\'s broad key, never the other way (user 2026-12-14)', async () => {
    localStorage.setItem('sales-auth', JSON.stringify({ state: { token: 't', user: { role: 'requester' } } }))
    vi.spyOn(epmsApi, 'get').mockResolvedValue({ permissions: { 'sales.read': true, 'sales.order.operate': true }, roles: ['sales_operator'] })
    const op = renderHook(() => usePermissions(), { wrapper })
    await waitFor(() => expect(op.result.current.data).toBeDefined())
    expect(op.result.current.can('sales.order.create')).toBe(true)      // through sales.order.operate
    expect(op.result.current.can('sales.transfer.create')).toBe(false)  // not its broad key
    vi.spyOn(epmsApi, 'get').mockResolvedValue({ permissions: { 'sales.read': true, 'sales.order.create': true, 'sales.transfer.create': true }, roles: ['sales_clerk'] })
    const clerk = renderHook(() => usePermissions(), { wrapper })
    await waitFor(() => expect(clerk.result.current.data).toBeDefined())
    expect(clerk.result.current.can('sales.order.create')).toBe(true)
    expect(clerk.result.current.can('sales.transfer.create')).toBe(true)
    expect(clerk.result.current.can('sales.order.operate')).toBe(false)
    expect(clerk.result.current.can('sales.transfer.manage')).toBe(false)
  })

  it('with sales.read the child key counts', async () => {
    localStorage.setItem('sales-auth', JSON.stringify({ state: { token: 't', user: { role: 'finance' } } }))
    vi.spyOn(epmsApi, 'get').mockResolvedValue({ permissions: { 'sales.read': true, 'sales.settle': true }, roles: ['finance'] })
    const { result } = renderHook(() => usePermissions(), { wrapper })
    await waitFor(() => expect(result.current.can('sales.settle')).toBe(true))
  })
})

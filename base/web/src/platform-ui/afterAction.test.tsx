import { renderHook, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { READ_WAIT_MS, useAfterAction } from './patterns/useAction'

// An action waits for the reads it starts before it says done (the list's "1 updated" does not take its place), but a
// read that never ends does not hold it.
describe('useAfterAction', () => {
  afterEach(() => vi.useRealTimers())

  function setup(read: () => Promise<number>) {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={qc}>{children}</QueryClientProvider>
    return renderHook(() => { useQuery({ queryKey: ['rows'], queryFn: read }); return useAfterAction() }, { wrapper })
  }

  it('a read that never ends: done is said after READ_WAIT_MS all the same', async () => {
    let first = true
    const { result } = setup(() => (first ? (first = false, Promise.resolve(1)) : new Promise<number>(() => {})))
    await waitFor(() => expect(first).toBe(false))
    vi.useFakeTimers()
    const after = vi.fn()
    const run = result.current(null, { after })
    await vi.advanceTimersByTimeAsync(READ_WAIT_MS - 100)
    expect(after).not.toHaveBeenCalled()  // still waiting for the read
    await vi.advanceTimersByTimeAsync(200)
    await run
    expect(after).toHaveBeenCalledTimes(1)
  })

  it('a read that lands: done at once after it', async () => {
    const { result } = setup(() => Promise.resolve(1))
    await waitFor(() => expect(result.current).toBeTypeOf('function'))
    const after = vi.fn()
    await result.current(null, { after })
    expect(after).toHaveBeenCalledTimes(1)
  })
})

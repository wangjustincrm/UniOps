/**
 * The evidence line of an approval-chain or rules answer (ISS-0284): no query
 * ran, so it must not read "query — 0 rows".
 */
import { beforeAll, describe, expect, it, vi } from 'vitest'
import { act, fireEvent, render, screen } from '@testing-library/react'
import { Assistant } from './Assistant'
import type { AssistantReply } from './types'

async function ask(reply: AssistantReply) {
  render(<Assistant ask={vi.fn().mockResolvedValue(reply)} />)
  fireEvent.click(screen.getByLabelText('Open assistant'))
  fireEvent.change(await screen.findByPlaceholderText('Ask a question…'), { target: { value: 'q' } })
  await act(async () => { fireEvent.click(screen.getByLabelText('Send')) })
}

describe('the evidence of an answer no query is behind', () => {
  beforeAll(() => {
    Element.prototype.scrollTo = vi.fn() as unknown as typeof Element.prototype.scrollTo
  })

  it('names the approval chain and its steps', async () => {
    await ask({ answer: 'x', kind: 'process', query: null,
      sources: { process: 'Custom Form', steps: 1, complete: true } })
    expect(await screen.findByText(/Show evidence · approval chain — Custom Form — 1 step$/)).toBeTruthy()
    expect(screen.queryByText(/0 rows/)).toBeNull()
  })

  it('says when a chain could not be read', async () => {
    await ask({ answer: 'x', kind: 'process', query: null,
      sources: { process: 'Custom Form', steps: 0, complete: false } })
    expect(await screen.findByText(/approval chain — Custom Form \(not all could be read\)/)).toBeTruthy()
  })

  it('counts the rules', async () => {
    await ask({ answer: 'x', kind: 'rules', query: null, sources: { rules: 2, areas: ['OA'], complete: true } })
    expect(await screen.findByText(/Show evidence · OA — 2 rules$/)).toBeTruthy()
    expect(screen.queryByText(/0 rows/)).toBeNull()
  })
})

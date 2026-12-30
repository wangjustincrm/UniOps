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
    expect(await screen.findByText(/^Evidence · approval chain — Custom Form — 1 step$/)).toBeTruthy()
    expect(screen.queryByText(/0 rows/)).toBeNull()
  })

  it('says when a chain could not be read', async () => {
    await ask({ answer: 'x', kind: 'process', query: null,
      sources: { process: 'Custom Form', steps: 0, complete: false } })
    expect(await screen.findByText(/approval chain — Custom Form \(not all could be read\)/)).toBeTruthy()
  })

  it('counts the rules', async () => {
    await ask({ answer: 'x', kind: 'rules', query: null, sources: { rules: 2, areas: ['OA'], complete: true } })
    expect(await screen.findByText(/^Evidence · OA — 2 rules$/)).toBeTruthy()
    expect(screen.queryByText(/0 rows/)).toBeNull()
  })
  it('is a plain line when there is nothing more to open (ISS-0454)', async () => {
    await ask({ answer: 'x', kind: 'rules', query: null, sources: { rules: 2, areas: ['OA'], complete: true } })
    await screen.findByText(/^Evidence · OA — 2 rules$/)
    expect(screen.queryByRole('button', { name: /evidence/i })).toBeNull()
  })

  it('opens a chain answer to its documents (ISS-0454)', async () => {
    await ask({ answer: 'x', kind: 'document_chain', query: null,
      sources: { document: 'PO-332-2610-01', documents: 5, complete: true, items: [
        { kind: 'Purchase request', number: 'PR-20261001-0001', status: 'Approved' },
        { kind: 'Purchase order', number: 'PO-332-2610-01', status: 'Fully Received' },
        { kind: 'Goods receipt', number: 'GR-20261005-0002', status: 'Collected' },
        { kind: 'Invoice', number: null, status: null, not_visible: true },
        { kind: 'Payment application', number: null, status: null, more: 2 },
      ] } })
    const toggle = await screen.findByRole('button', { name: /Show evidence · PO-332-2610-01 — chain of 5 documents/ })
    fireEvent.click(toggle)
    const list = screen.getByRole('list', { name: 'Documents in this answer' })
    expect(list.querySelectorAll('li')).toHaveLength(5)
    expect(list.textContent).toContain('GR-20261005-0002 · Collected')
    expect(list.textContent).toContain('Invoice — not visible to you')
    expect(list.textContent).toContain('Payment application — 2 more not listed')
  })
})

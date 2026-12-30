/**
 * A long answer comes in two layers: what is always shown (the conclusion,
 * steps, numbers) and the background that can be folded away. `answer` still
 * holds the whole text, so anything that reads it never loses the folded part.
 */
import { beforeAll, describe, expect, it, vi } from 'vitest'
import { act, fireEvent, render, screen } from '@testing-library/react'
import { Assistant } from './Assistant'
import type { AssistantReply, AssistantTurn } from './types'

const SHOWN = 'PO-079-2605-03 is **Issued**.'
const MORE = 'Rule PUR-12: a PO is issued once the last approver signs.'
const FULL = `${SHOWN}\n\n${MORE}`

const layered: AssistantReply = {
  answer: FULL, kind: 'answer', query: null, sources: null,
  layers: { shown: SHOWN, more: MORE },
}

async function send(text: string) {
  fireEvent.change(await screen.findByPlaceholderText('Ask a question…'), { target: { value: text } })
  await act(async () => { fireEvent.click(screen.getByLabelText('Send')) })
}

async function open(ask: (...a: unknown[]) => Promise<AssistantReply>) {
  render(<Assistant ask={ask as never} />)
  fireEvent.click(screen.getByLabelText('Open assistant'))
  await send('q')
}

describe('foldable details of an answer', () => {
  beforeAll(() => {
    Element.prototype.scrollTo = vi.fn() as unknown as typeof Element.prototype.scrollTo
  })

  it('shows the conclusion and folds the details until asked', async () => {
    await open(vi.fn().mockResolvedValue(layered))

    expect(await screen.findByText('Issued')).toBeTruthy()
    expect(screen.queryByText(MORE)).toBeNull()
    const toggle = screen.getByRole('button', { name: 'More details' })
    expect(toggle.tagName).toBe('BUTTON')
    expect(toggle.getAttribute('aria-expanded')).toBe('false')

    fireEvent.click(toggle)
    expect(screen.getByText(MORE)).toBeTruthy()
    expect(toggle.getAttribute('aria-expanded')).toBe('true')
    expect(toggle.textContent).toContain('Hide details')
    const region = document.getElementById(toggle.getAttribute('aria-controls') ?? '')
    expect(region?.textContent).toContain(MORE)

    fireEvent.click(toggle)
    expect(screen.queryByText(MORE)).toBeNull()
    expect(toggle.getAttribute('aria-expanded')).toBe('false')
  })

  it('renders an answer without layers as before, with no toggle', async () => {
    await open(vi.fn().mockResolvedValue({ answer: FULL, kind: 'answer', query: null, sources: null }))

    expect(await screen.findByText(MORE)).toBeTruthy()
    expect(screen.getByText('Issued')).toBeTruthy()
    expect(screen.queryByRole('button', { name: /More details|Hide details/ })).toBeNull()
  })

  it('has no toggle when there is nothing to fold', async () => {
    await open(vi.fn().mockResolvedValue({
      ...layered, answer: SHOWN, layers: { shown: SHOWN, more: '  \n ' },
    }))

    expect(await screen.findByText('Issued')).toBeTruthy()
    expect(screen.queryByRole('button', { name: /More details|Hide details/ })).toBeNull()
  })

  it('starts each new answer folded', async () => {
    await open(vi.fn().mockResolvedValue(layered))
    fireEvent.click(await screen.findByRole('button', { name: 'More details' }))
    await send('again')

    const toggles = screen.getAllByRole('button', { name: /More details|Hide details/ })
    expect(toggles).toHaveLength(2)
    expect(toggles[0].getAttribute('aria-expanded')).toBe('true')
    expect(toggles[1].getAttribute('aria-expanded')).toBe('false')
    expect(screen.getAllByText(MORE)).toHaveLength(1)
  })

  it('sends the whole answer, folded part included, back as history', async () => {
    const ask = vi.fn().mockResolvedValue(layered)
    await open(ask)
    await screen.findByRole('button', { name: 'More details' })
    await send('and the vendor?')

    const history = ask.mock.calls[1][2] as AssistantTurn[]
    expect(history[1]).toMatchObject({ role: 'assistant', text: FULL })
  })

  it('applies only the top-level layers to a reply of several parts', async () => {
    await open(vi.fn().mockResolvedValue({
      answer: FULL, kind: 'parts', query: null, sources: null,
      layers: { shown: SHOWN, more: MORE },
      parts: [
        { question: 'a', answer: SHOWN, kind: 'answer', query: null, sources: null,
          layers: { shown: 'part shown', more: 'part more' } },
      ],
    }))

    expect(await screen.findAllByRole('button', { name: 'More details' })).toHaveLength(1)
    expect(screen.queryByText('part shown')).toBeNull()
  })
})

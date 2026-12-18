import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { RuleFieldInfo } from '../identity/client'
import { RuleSentence } from './RuleSentence'

const FIELDS = [{ name: 'host_id', label: 'Host', kind: 'person', tree: null, ops: ['eq'], choices: [],
  variables: [{ name: 'me.user_id', label: 'Me', many: false, ops: ['eq'] }] }] as unknown as RuleFieldInfo[]

describe('RuleSentence', () => {
  it('the sentence from the parts, and it follows them (never hand-written)', () => {
    const parts = { who: ['Hosts'], verb: 'cancel', one: 'visit', many: 'visits', from: ['Confirmed'] }
    const { rerender } = render(<RuleSentence parts={parts} fields={FIELDS} />)
    expect(screen.getByText('Hosts can cancel a visit while it is Confirmed.')).toBeInTheDocument()
    rerender(<RuleSentence parts={{ ...parts, criteria: { field: 'host_id', op: 'eq', value: { var: 'me.user_id' } }, reason: 'required' }} fields={FIELDS} />)
    expect(screen.getByText('Hosts can cancel a visit while it is Confirmed, for visits where Host is Me; a reason is required.')).toBeInTheDocument()
  })
  it('live: a polite live region beside an editor; not live: none', () => {
    const parts = { who: [], verb: 'archive', one: 'order', many: 'orders' }
    const { container, rerender } = render(<RuleSentence parts={parts} />)
    expect(container.querySelector('[data-rule-sentence]')).not.toHaveAttribute('aria-live')
    rerender(<RuleSentence parts={parts} live as="span" />)
    const el = container.querySelector('[data-rule-sentence]')!
    expect(el).toHaveAttribute('aria-live', 'polite')
    expect(el.tagName).toBe('SPAN')
    expect(el).toHaveTextContent('No role can archive an order.')
  })
})

import { describe, expect, it } from 'vitest'
import { placeOrderResult } from './placeOrderResult'

describe('Place Order result (ISS-0386, PT-005)', () => {
  it('says the email was not sent and what to do', () => {
    const r = placeOrderResult('email', false, 'vendor@example.test')
    expect(r.tone).toBe('warning')
    expect(r.title).toBe('Order Placed — Email Not Sent')
    expect(r.lines.join(' ')).toMatch(/could not be sent/)
    expect(r.lines.join(' ')).toMatch(/send it to the vendor from your own mailbox/)
  })

  it('reads as before when the email went out', () => {
    expect(placeOrderResult('email', true, 'v@x.test')).toEqual({
      tone: 'success', title: 'Email Sent — Order Placed',
      lines: ['PO email sent to v@x.test.', 'PO status updated to Issued.'] })
  })

  it('says nothing about an email for an online order', () => {
    expect(placeOrderResult('online', null, '').title).toBe('Order Confirmed')
  })
})

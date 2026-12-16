import { describe, expect, it } from 'vitest'
import { canResendPoEmail, placeOrderResult } from './placeOrderResult'

describe('Place Order result (ISS-0386, PT-005)', () => {
  it('says the email was not sent and what to do', () => {
    const r = placeOrderResult('email', false, 'vendor@example.test')
    expect(r.tone).toBe('warning')
    expect(r.title).toBe('Order Placed — Email Not Sent')
    expect(r.lines.join(' ')).toMatch(/could not be sent/)
    expect(r.lines.join(' ')).toMatch(/Resend Email/)
    expect(r.lines.join(' ')).toMatch(/send it to the vendor from your own mailbox/)
  })

  it('names the reason when the API gives one', () => {
    const r = placeOrderResult('email', false, 'v@x.test', 'PO PDF could not be attached')
    expect(r.lines).toContain('Reason: PO PDF could not be attached')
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

describe('Resend Email (ISS-0386)', () => {
  it('is offered on an order placed by email whose email was not sent', () => {
    expect(canResendPoEmail({ place_order_method: 'email', status: 'issued', vendor_email_failed_at: '2026-12-15T10:00:00Z' })).toBe(true)
    expect(canResendPoEmail({ place_order_method: 'email', status: 'partially_received', vendor_email_failed_at: '2026-12-15T10:00:00Z' })).toBe(true)
    expect(canResendPoEmail({ place_order_method: 'email', status: 'fully_received', vendor_email_failed_at: '2026-12-15T10:00:00Z' })).toBe(true)
  })

  it('is not offered online, before placing, or on a cancelled / closed PO', () => {
    expect(canResendPoEmail({ place_order_method: 'online', status: 'issued' })).toBe(false)
    expect(canResendPoEmail({ place_order_method: null, status: 'approved' })).toBe(false)
    expect(canResendPoEmail({ place_order_method: 'email', status: 'cancelled', vendor_email_failed_at: '2026-12-15T10:00:00Z' })).toBe(false)
    expect(canResendPoEmail({ place_order_method: 'email', status: 'closed', vendor_email_failed_at: '2026-12-15T10:00:00Z' })).toBe(false)
    expect(canResendPoEmail({ place_order_method: 'email', status: 'issued', vendor_email_failed_at: null })).toBe(false)
  })
})

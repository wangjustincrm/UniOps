import { describe, expect, it } from 'vitest'
import { notMatchedInvoices } from './UnmatchedInvoiceNotice'

const inv = (ref: string, status: string) => ({ internal_ref: ref, status })

describe('notMatchedInvoices (ISS-0174)', () => {
  it('flags Exception and Unmatched invoices', () => {
    const got = notMatchedInvoices([inv('A', 'matched'), inv('B', 'exception'), inv('C', 'unmatched')])
    expect(got.map((i) => i.internal_ref)).toEqual(['B', 'C'])
  })

  it('says nothing when every ticked invoice is matched', () => {
    expect(notMatchedInvoices([inv('A', 'matched'), inv('B', 'approved')])).toEqual([])
  })

  it('says nothing when no invoice is ticked', () => {
    expect(notMatchedInvoices([])).toEqual([])
  })
})

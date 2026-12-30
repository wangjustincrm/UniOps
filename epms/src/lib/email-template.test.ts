import { describe, expect, it } from 'vitest'
import { renderTemplate, templateUnknownVars, type EmailVars } from './email-template'
import { useCompanyStore } from '@/stores/company.store'

const vars = { po_number: 'PO-20261223-0001', company_name: 'CRM', vendor_name: 'Acme' } as unknown as EmailVars

describe('PO email template (ISS-0452)', () => {
  it('fills single-brace variables', () => {
    expect(renderTemplate('Purchase Order {po_number} — {company_name}', vars)).toBe('Purchase Order PO-20261223-0001 — CRM')
  })

  it('reads the old double-brace form the same, instead of printing "{PO-…}"', () => {
    expect(renderTemplate('Purchase Order {{po_number}} — {{ company_name }}', vars)).toBe('Purchase Order PO-20261223-0001 — CRM')
  })

  it('leaves an unknown variable out of the text and names it', () => {
    expect(renderTemplate('Dear {vendor_name}{contact_person},', vars)).toBe('Dear Acme,')
    expect(templateUnknownVars('Dear {vendor_name}{contact_person},', 'PO {{po_numbr}} {po_number}')).toEqual(['{contact_person}', '{po_numbr}'])
  })

  it('the default template uses only known variables', () => {
    const { poEmailSubject, poEmailBody } = useCompanyStore.getState().settings
    expect(poEmailSubject).toContain('{po_number}')
    expect(poEmailSubject + poEmailBody).not.toContain('{{')
    expect(templateUnknownVars(poEmailSubject, poEmailBody)).toEqual([])
  })
})

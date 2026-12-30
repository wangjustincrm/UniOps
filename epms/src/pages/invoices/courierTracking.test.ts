import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import { normalizeTracking, otherPackages, splitPackages, trackingChangeNotice, trackingEdit } from './courierTracking'

// ISS-0297 point 2 / FRT-007: on an unfinalised courier invoice each line's
// tracking numbers can be changed; the invoice page showed them as text only.
describe('courier invoice line tracking-number edit (FRT-007)', () => {
  const line = { tracking_no: '1Z999AA10123456784', package_tracking_nos: ['1Z999AA10123456784', '1Z999AA10123456785'] }

  it('normalises like the server', () => {
    expect(normalizeTracking(' 1z-999.aa 101 ')).toBe('1Z999AA101')
    expect(splitPackages('a, b;c  d')).toEqual(['a', 'b', 'c', 'd'])
    expect(otherPackages(line)).toEqual(['1Z999AA10123456785'])
  })

  it('sends nothing when the numbers are unchanged (a PATCH would mark the line set by hand)', () => {
    expect(trackingEdit(line, '1Z999AA10123456784', '1Z999AA10123456785')).toBeNull()
    expect(trackingEdit(line, '1z 999 aa1 0123456784', '1z999aa10123456785,')).toBeNull()
  })

  it('sends the new lead number with the whole package list, so the old number does not stay', () => {
    expect(trackingEdit(line, '1Z999AA10123456799', '1Z999AA10123456785')).toEqual({
      tracking_no: '1Z999AA10123456799',
      package_tracking_nos: ['1Z999AA10123456799', '1Z999AA10123456785'],
    })
  })

  it('changes, adds or removes the other package numbers', () => {
    expect(trackingEdit(line, '1Z999AA10123456784', '')).toEqual({
      tracking_no: '1Z999AA10123456784', package_tracking_nos: ['1Z999AA10123456784'],
    })
    expect(trackingEdit(line, '1Z999AA10123456784', 'P2, p3, P2, 1Z999AA10123456784')).toEqual({
      tracking_no: '1Z999AA10123456784', package_tracking_nos: ['1Z999AA10123456784', 'P2', 'P3'],
    })
  })

  it('an emptied lead number is not saved (the field goes back), like an emptied amount', () => {
    expect(trackingEdit(line, '  ', 'P2')).toBeNull()
  })

  it('a line without a tracking number can be given one', () => {
    expect(trackingEdit({ tracking_no: null, package_tracking_nos: [] }, 'abc-1', '')).toEqual({
      tracking_no: 'ABC1', package_tracking_nos: ['ABC1'],
    })
  })

  it('the invoice page edits it only while the line is editable, text otherwise', () => {
    const src = fs.readFileSync(path.join(__dirname, 'CourierInvoiceView.tsx'), 'utf8')
    const cell = src.slice(src.indexOf('aria-label={`Line ${index} tracking number`}') - 900,
      src.indexOf('aria-label={`Line ${index} tracking number`}') + 900)
    expect(cell).toContain('{editable ? (')
    expect(cell).toContain('onBlur={commitTracking}')
    expect(cell).toContain('{l.tracking_no ?? \'—\'}')
    expect(src).toContain('trackingEdit(l, trk, pkgs)')
  })
})

// ISS-0297 point 3: the line follows its new number; a changed shipment or
// cost center is said on the line (Tong: "一定要有提示").
describe('notice after a tracking-number change', () => {
  const qa = { shipment_id: 'A', cost_center_id: 'qa', cost_center_code: 'LAB-1', cost_center_name: 'QA Lab', match_status: 'auto' }

  it('names the old and the new cost center when the line moved to another shipment', () => {
    const sales = { shipment_id: 'B', cost_center_id: 'sales', cost_center_code: 'SELL-1', cost_center_name: 'Sales', match_status: 'auto' }
    expect(trackingChangeNotice(qa, sales)).toBe(
      'Tracking number changed: the line now matches the shipment registered under this number. '
      + 'Cost center changed from LAB-1 — QA Lab to SELL-1 — Sales. Choose another one if needed.')
  })

  it('says when no shipment has the number and the cost center was removed', () => {
    const none = { shipment_id: null, cost_center_id: null, cost_center_code: null, cost_center_name: null, match_status: 'unregistered' }
    expect(trackingChangeNotice(qa, none)).toBe(
      'Tracking number changed: no registered shipment has this number, so the line is Not registered. '
      + 'Cost center LAB-1 — QA Lab was removed — choose a cost center.')
  })

  it('names Billed before and project matches', () => {
    expect(trackingChangeNotice(qa, { ...qa, shipment_id: 'C', match_status: 'duplicate_billing' }))
      .toBe('Tracking number changed: the line now matches a shipment already billed on another invoice (Billed before).')
    expect(trackingChangeNotice({ ...qa, shipment_id: null, cost_center_id: null, cost_center_code: null },
      { ...qa, shipment_id: 'P', cost_center_id: 'rd', cost_center_code: 'RD-1', cost_center_name: 'R&D', match_status: 'project' }))
      .toBe('Tracking number changed: the line now matches a project shipment. Cost center set to RD-1 — R&D. Choose another one if needed.')
  })

  it('says nothing when neither the shipment nor the cost center changed', () => {
    expect(trackingChangeNotice(qa, { ...qa })).toBeNull()
  })

  it('is shown on the invoice page line', () => {
    const page = fs.readFileSync(path.join(__dirname, 'CourierInvoiceView.tsx'), 'utf8')
    expect(page).toContain('trackingChangeNotice(')
    expect(page).toMatch(/role="status"/)
  })
})

import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import { dateRangeParams, visibleReports } from './reportCentre'

describe('Report Centre dates (ISS-0369)', () => {
  it('sends no date that is empty', () => {
    expect(dateRangeParams({ date_from: '', date_to: '' })).toEqual({})
    expect(dateRangeParams({ date_from: '2026-12-01', date_to: '' })).toEqual({ date_from: '2026-12-01' })
    expect(dateRangeParams({ date_from: '', date_to: '2026-12-10' })).toEqual({ date_to: '2026-12-10' })
  })

  it('sends both when both are filled', () => {
    const both = { date_from: '2026-12-01', date_to: '2026-12-10' }
    expect(dateRangeParams(both)).toEqual(both)
  })

  it('every card with a date range goes through it', () => {
    const src = fs.readFileSync(path.join(__dirname, '../pages/reports/ReportCentrePage.tsx'), 'utf8')
    expect(src).not.toContain('...dates,')
    expect(src.match(/\.\.\.dateRangeParams\(dates\)/g)).toHaveLength(5)
  })
})

describe('Report Centre cards (ISS-0361)', () => {
  it('Warehouse Staff see Goods Receipts and Vendors only', () => {
    expect(visibleReports('warehouse_staff', { view_gr: true, 'epms.gr.receive': true })).toEqual(['gr', 'vendors'])
  })

  it('the Budget card follows the Budget Dashboard permission', () => {
    const views = { view_pr: true, view_po: true, view_gr: true, view_invoice: true, view_pa: true }
    expect(visibleReports('requester', views)).toEqual(['pr', 'po', 'gr', 'invoices', 'pa', 'vendors'])
    expect(visibleReports('dept_manager', { ...views, view_budget_dashboard: true })).toContain('budget')
  })

  it('a System Admin sees all seven', () => {
    expect(visibleReports('system_admin', undefined)).toHaveLength(7)
  })

  it('only Vendors needs no permission', () => {
    expect(visibleReports('requester', undefined)).toEqual(['vendors'])
  })
})

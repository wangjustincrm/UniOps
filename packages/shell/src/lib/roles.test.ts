import { ROLE_LABELS, roleLabel } from './roles'

describe('roleLabel (PORTAL.md §4.2 role labels)', () => {
  it('uses the PRD label, with acronyms in capitals (ISS-0307)', () => {
    expect(roleLabel('finance_bp')).toBe('Finance BP')
    expect(roleLabel('ap_clerk')).toBe('AP Clerk')
    expect(roleLabel('procurement_officer')).toBe('Procurement Officer')
    expect(roleLabel('warehouse_staff')).toBe('Warehouse Staff')
    expect(roleLabel('system_admin')).toBe('System Admin')
    expect(roleLabel('erp_pa_officer')).toBe('ERP PA Officer')
    expect(roleLabel('cfo')).toBe('CFO')
    expect(roleLabel('hr')).toBe('HR')
    expect(roleLabel('gm')).toBe('General Manager')
    expect(roleLabel('opm')).toBe('Operations Manager')
    expect(roleLabel('dept_manager')).toBe('Department Manager')
    expect(roleLabel('director')).toBe('Director')
  })
  it('covers every role code of the §4.2 table', () => {
    const prd = ['requester', 'dept_admin', 'dept_manager', 'supervisor', 'director', 'gm', 'opm',
      'procurement_officer', 'procurement_manager', 'warehouse_staff', 'ap_clerk', 'finance_bp',
      'finance_manager', 'finance_director', 'vendor_manager', 'cfo', 'auditor', 'erp_pa_officer',
      'payment_officer', 'hr', 'system_admin']
    expect(Object.keys(ROLE_LABELS).sort()).toEqual([...prd].sort())
  })
  it('title-cases a code that is not in the table, empty for none', () => {
    expect(roleLabel('zone_manager')).toBe('Zone Manager')
    expect(roleLabel('custom')).toBe('Custom')
    expect(roleLabel('')).toBe('')
    expect(roleLabel(undefined)).toBe('')
    expect(roleLabel(null)).toBe('')
  })
})

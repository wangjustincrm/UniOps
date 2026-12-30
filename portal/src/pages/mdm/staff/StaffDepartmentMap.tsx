import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { SortTh, useSortableRows, Select, TBody, THead, Table, Td, Tr, Card, ClampText, TableScroll } from '@uniops/shell'
import { mdmApi } from '@/lib/api'
import { StaffShell, useStaffPerm, type Department } from './shared'

interface MapRow {
  adp_department: string; employees: number; department_id: string | null
  choose_per_employee: boolean; mapped: boolean
}
type Key = 'adp_department' | 'employees' | 'department'
const CHOOSE = '__choose__'
const CHOOSE_LABEL = 'Choose per employee'
const UNMAPPED_LABEL = 'Unmapped'

export default function StaffDepartmentMap() {
  const qc = useQueryClient()
  const { can } = useStaffPerm()
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)
  const { data } = useQuery<{ items: MapRow[] }>({
    queryKey: ['staff-department-map'], queryFn: () => mdmApi.get('/staff/department-map'),
  })
  const { data: depts } = useQuery<{ items: Department[] }>({
    queryKey: ['portal-departments'], queryFn: () => mdmApi.get('/departments'),
  })
  // The text the row's select shows: what the column sorts by (EPMS.md UI-SORT-002).
  const departmentText = (r: MapRow) => (r.choose_per_employee ? CHOOSE_LABEL
    : depts?.items.find((d) => d.id === r.department_id)?.name ?? UNMAPPED_LABEL)
  const { rows, sort, onSort } = useSortableRows<MapRow, Key>(data?.items ?? [], {
    adp_department: (r) => r.adp_department,
    employees: (r) => r.employees,
    department: departmentText,
  })

  const save = async (row: MapRow, value: string) => {
    if (busy || !value) return
    setBusy(true); setError(''); setNotice('')
    try {
      const { applied } = await mdmApi.put<{ applied: number }>('/staff/department-map', value === CHOOSE
        ? { adp_department: row.adp_department, department_id: null, choose_per_employee: true }
        : { adp_department: row.adp_department, department_id: value, choose_per_employee: false })
      qc.invalidateQueries({ queryKey: ['staff-department-map'] })
      qc.invalidateQueries({ queryKey: ['staff-import-current'] })
      qc.invalidateQueries({ queryKey: ['staff'] })
      if (applied) setNotice(`${applied} waiting employee(s) now have this department.`)
    } catch (e) { setError((e as Error).message) } finally { setBusy(false) }
  }

  return (
    <StaffShell permission="employee.view">
      <p className="mb-3 text-sm text-fg-muted">
        The department an import gives a new employee, or one whose ADP department changed. Saving also fills it in
        for employees waiting on Needs department. It is a default: a department chosen by hand on an employee stays
        until their ADP department changes.
      </p>
      {error && <p className="mb-3 text-sm text-danger-fg">{error}</p>}
      {notice && <p className="mb-3 text-sm text-primary-700">{notice}</p>}
      <Card className="overflow-hidden">
        <TableScroll bare maxHeight="max-h-[calc(100vh-280px)]">
          <Table fit>
            <THead><Tr>
              <SortTh label="ADP Department" sortKey="adp_department" sort={sort} onSort={onSort} />
              <SortTh label="Employees" sortKey="employees" sort={sort} onSort={onSort} />
              <SortTh label="UniOps Department" sortKey="department" sort={sort} onSort={onSort} />
            </Tr></THead>
            <TBody>
              {rows.map((r) => (
                <Tr key={r.adp_department}>
                  <Td><ClampText>{r.adp_department || '(empty)'}</ClampText></Td>
                  <Td>{r.employees}</Td>
                  <Td>
                    <Select disabled={!can('employee.edit') || busy}
                      aria-label={`UniOps department for ${r.adp_department || 'empty'}`}
                      value={r.choose_per_employee ? CHOOSE : r.department_id ?? ''}
                      onChange={(e) => save(r, e.target.value)}>
                      <option value="">{UNMAPPED_LABEL}</option>
                      <option value={CHOOSE}>{CHOOSE_LABEL}</option>
                      {depts?.items.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
                    </Select>
                  </Td>
                </Tr>
              ))}
            </TBody>
          </Table>
          {!data?.items.length && <p className="py-8 text-center text-sm text-fg-muted">ADP departments appear here once a roster has been uploaded.</p>}
        </TableScroll>
      </Card>
    </StaffShell>
  )
}

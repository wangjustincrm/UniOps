import { useEffect, useState } from 'react'
import { Plus } from 'lucide-react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import {
  Alert, Badge, Button, Checkbox, EmptyState, FormField, Input, LoadingState, Modal, PageHeader, TBody, THead, Table,
  TableScroll, Td, Textarea, Th, Tr,
} from '@uniops/shell'
import { formatDate, formatDateTime } from '@/lib/utils'
import { type EmployeeHit, type UserHit, oversightApi, searchUsers, useDepartments, useGrants } from '@/lib/performance'
import { EmployeePicker } from './components/EmployeePicker'

/** PR-CFG-09: who else may read closed results, for which departments or people. */
export default function GrantsPage() {
  const qc = useQueryClient()
  const { data, isLoading, error } = useGrants()
  const depts = useDepartments()
  const [adding, setAdding] = useState(false)
  const revoke = useMutation({ mutationFn: (id: string) => oversightApi.revoke(id), onSuccess: () => qc.invalidateQueries({ queryKey: ['perf', 'grants'] }) })
  const deptName = (id: string) => depts.data?.items.find((d) => d.id === id)?.name ?? id
  return (
    <>
      <PageHeader title="Viewer access"
        description="Read-only access to the closed results of departments or named employees, e.g. for an executive. Private notes, signed copies and activity stay hidden; every view is logged."
        actions={<Button size="md" onClick={() => setAdding(true)}><Plus className="h-4 w-4" />Grant access</Button>} />
      {(error || revoke.error) && <Alert tone="danger" className="mb-3">{((error || revoke.error) as Error).message}</Alert>}
      {isLoading ? <LoadingState /> : !data?.items.length ? <EmptyState title="Nobody has viewer access." /> : (
        <TableScroll>
          <Table>
            <THead><Tr><Th>Person</Th><Th>Scope</Th><Th>Until</Th><Th>Granted</Th><Th>Status</Th><Th /></Tr></THead>
            <TBody>
              {data.items.map((g) => (
                <Tr key={g.id} muted={!g.active}>
                  <Td className="font-medium text-fg">{g.grantee_name}{g.note && <div className="text-xs font-normal text-fg-muted">{g.note}</div>}</Td>
                  <Td>
                    {g.department_ids.length > 0 && <div>Departments: {g.department_ids.map(deptName).join(', ')}</div>}
                    {g.employee_ids.length > 0 && <div>{g.employee_ids.length} named employee(s)</div>}
                  </Td>
                  <Td className="whitespace-nowrap">{g.ends_on ? formatDate(g.ends_on) : 'No end date'}</Td>
                  <Td className="whitespace-nowrap">{g.granted_by_name}<div className="text-xs text-fg-muted">{formatDateTime(g.created_at)}</div></Td>
                  <Td>{g.active ? <Badge variant="success">Active</Badge>
                    : <Badge variant="neutral">{g.revoked_at ? `Revoked by ${g.revoked_by_name}` : 'Ended'}</Badge>}</Td>
                  <Td align="right">{g.active && <Button variant="link" className="text-xs" disabled={revoke.isPending} onClick={() => revoke.mutate(g.id)}>Revoke</Button>}</Td>
                </Tr>
              ))}
            </TBody>
          </Table>
        </TableScroll>
      )}
      {adding && <GrantModal onClose={() => setAdding(false)} />}
    </>
  )
}

function UserPicker({ value, onChange }: { value: UserHit | null; onChange: (u: UserHit | null) => void }) {
  const [text, setText] = useState('')
  const [hits, setHits] = useState<UserHit[]>([])
  useEffect(() => {
    if (!text.trim() || value) { setHits([]); return }
    const t = setTimeout(() => { searchUsers(text.trim()).then((r) => setHits(r.items)).catch(() => setHits([])) }, 250)
    return () => clearTimeout(t)
  }, [text, value])
  if (value) return (
    <div className="flex items-center justify-between rounded-lg border border-line px-3 py-2 text-sm">
      <span><b>{value.name}</b> <span className="text-fg-muted">{value.email}</span></span>
      <button type="button" className="text-xs text-primary-700 hover:underline" onClick={() => { onChange(null); setText('') }}>Change</button>
    </div>
  )
  return (
    <div>
      <Input className="w-full" placeholder="Search name or e-mail" value={text} onChange={(e) => setText(e.target.value)} />
      {hits.length > 0 && (
        <ul className="mt-1 max-h-48 overflow-auto rounded-lg border border-line">
          {hits.map((u) => (
            <li key={u.id}><button type="button" className="block w-full px-3 py-1.5 text-left text-sm hover:bg-surface-subtle" onClick={() => onChange(u)}>
              {u.name} <span className="text-fg-muted">{u.email}</span></button></li>
          ))}
        </ul>
      )}
    </div>
  )
}

function GrantModal({ onClose }: { onClose: () => void }) {
  const qc = useQueryClient()
  const depts = useDepartments()
  const [user, setUser] = useState<UserHit | null>(null)
  const [deptIds, setDeptIds] = useState<string[]>([])
  const [people, setPeople] = useState<EmployeeHit[]>([])
  const [endsOn, setEndsOn] = useState('')
  const [note, setNote] = useState('')
  const save = useMutation({
    mutationFn: () => oversightApi.grant({ grantee_user_id: user!.id, department_ids: deptIds, employee_ids: people.map((p) => p.id),
                                            ends_on: endsOn || null, note: note || null }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['perf', 'grants'] }); onClose() },
  })
  return (
    <Modal open onClose={onClose} busy={save.isPending} title="Grant viewer access" size="lg"
      footer={<>
        <Button variant="secondary" size="md" onClick={onClose} disabled={save.isPending}>Cancel</Button>
        <Button size="md" disabled={!user || (!deptIds.length && !people.length) || save.isPending} onClick={() => save.mutate()}>Grant</Button>
      </>}>
      <div className="space-y-4">
        <FormField label="Person" required><UserPicker value={user} onChange={setUser} /></FormField>
        <FormField label="Departments" hint="Every closed review in these departments.">
          <div className="max-h-40 space-y-1 overflow-auto rounded-lg border border-line p-2">
            {depts.data?.items.map((d) => (
              <div key={d.id}><Checkbox label={d.name} checked={deptIds.includes(d.id)}
                onChange={(e) => setDeptIds((x) => (e.target.checked ? [...x, d.id] : x.filter((y) => y !== d.id)))} /></div>
            ))}
          </div>
        </FormField>
        <FormField label="Named employees" hint="In addition to the departments.">
          <EmployeePicker value={null} onChange={(e) => e && setPeople((x) => (x.some((y) => y.id === e.id) ? x : [...x, e]))} />
          {people.length > 0 && (
            <ul className="mt-2 space-y-1 text-sm">
              {people.map((p) => <li key={p.id} className="flex justify-between">{p.name} · {p.employee_number}
                <button type="button" className="text-xs text-primary-700 hover:underline" onClick={() => setPeople((x) => x.filter((y) => y.id !== p.id))}>Remove</button></li>)}
            </ul>
          )}
        </FormField>
        <div className="grid gap-3 sm:grid-cols-2">
          <FormField label="Until (optional)"><Input type="date" value={endsOn} onChange={(e) => setEndsOn(e.target.value)} /></FormField>
        </div>
        <FormField label="Note"><Textarea className="w-full" rows={2} placeholder="Why, e.g. promotion panel 2027" value={note} onChange={(e) => setNote(e.target.value)} /></FormField>
        {save.error && <Alert tone="danger">{(save.error as Error).message}</Alert>}
      </div>
    </Modal>
  )
}

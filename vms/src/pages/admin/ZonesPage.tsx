/** Access zones editor (replaced the Quality Manager roster, 2026-10).
 *
 * Each zone is something a visit can be booked for. Per zone:
 *  - GMP-grade → health declaration before the badge prints, training / PPE
 *    confirmation at check-in, counted in the GMP / Lab reports;
 *  - managers → who approves at the "Zone Manager" step of the VMS approval
 *    workflow (any one of them). No managers = the visit needs no approval.
 *
 * A zone's code never changes (visits keep it). A zone that visits use can be
 * retired, not deleted.
 */
import { useState } from 'react'
import { Plus, Search, X } from 'lucide-react'
import { RowAction, Button, IconButton, Checkbox, Input, MenuItem, Modal, TBody, THead, Table, Td, Th, Tr, Badge, Card, ClampText, TableActions, TableScroll, useConfirmDialog } from '@uniops/shell'
import {
  useCreateZone, useDeleteZone, useUpdateZone, useUserDirectory, useZones,
  type UserBrief, type Zone,
} from '@/services/api'

// A light check before saving; the server validates the address properly.
const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/

export default function ZonesPage() {
  const { data: zones, isLoading, error } = useZones()
  const update = useUpdateZone()
  const remove = useDeleteZone()
  const [editing, setEditing] = useState<Zone | 'new' | null>(null)
  const busy = update.isPending || remove.isPending
  const actionError = update.error ?? remove.error
  const dlg = useConfirmDialog()

  return (
    <div className="max-w-5xl">
      {dlg.dialog}
      <div className="flex items-start justify-between gap-4">
        <div>
          <h2 className="text-base font-semibold text-fg">Access Zones</h2>
          <p className="mt-0.5 max-w-3xl text-xs text-fg-muted">
            The zones a visit can be booked for. A zone with <span className="font-medium">zone managers</span> needs
            approval — any one of its managers approves at the “Zone Manager” step of the VMS visit
            workflow (Portal → Admin → Approval Workflows). A zone with <span className="font-medium">no managers
            needs no approval</span>: its visits are confirmed when booked. <span className="font-medium">GMP-grade</span> zones
            need a passing health declaration before the badge prints, training / PPE confirmation at
            check-in, and count in the GMP reports.
          </p>
        </div>
        <Button size="md" className="shrink-0" onClick={() => setEditing('new')}>
          <Plus className="h-4 w-4" /> Add zone
        </Button>
      </div>

      {(error || actionError) && (
        <p className="mt-3 rounded-md bg-danger-soft px-3 py-2 text-xs text-danger-fg">
          {(error ?? actionError)?.message}
        </p>
      )}

      <Card inset className="mt-4 overflow-hidden">
        <TableScroll scroll="x" bare>
        <Table density="compact" fit>
          <THead>
            <Tr>
              <Th>Zone</Th>
              <Th>GMP-grade</Th>
              <Th>Zone managers (approval)</Th>
              <Th>Area supervisor</Th>
              <Th>Visits</Th>
              <Th>Status</Th>
              {/* Fixed width + start-aligned buttons: Edit and Retire / Reactivate sit at
                  the same place on every row whether or not the row also has a Delete
                  button (ISS-0306 point 10). */}
              <Th pin="end" className="w-44"><span className="sr-only">Actions</span></Th>
            </Tr>
          </THead>
          <TBody>
            {isLoading && (
              <Tr><Td colSpan={7} className="text-xs text-fg-muted">Loading…</Td></Tr>
            )}
            {zones?.map((z) => (
              <Tr key={z.id} className={`border-t border-line-subtle ${z.is_active ? '' : 'text-fg-muted'}`}>
                <Td>
                  <ClampText className="font-medium">{z.name}</ClampText>
                  <p className="font-mono text-2xs text-fg-muted">{z.code}</p>
                </Td>
                <Td>{z.gmp_grade ? 'Yes' : '—'}</Td>
                <Td>
                  {z.managers.length === 0
                    ? <span className="text-xs text-fg-muted">None — no approval needed</span>
                    : (
                      <div className="flex flex-wrap gap-1">
                        {z.managers.map((m) => (
                          <Badge key={m.id} title={m.email}
                            variant={m.is_active ? 'accent' : 'danger'} className={m.is_active ? undefined : 'line-through'}>
                            {m.name}
                          </Badge>
                        ))}
                        {z.managers.every((m) => !m.is_active) && (
                          <span className="text-xs text-danger-fg">No active manager — visits cannot be submitted</span>
                        )}
                      </div>
                    )}
                </Td>
                <Td className="text-xs text-fg-secondary">{z.supervisor_email ?? '—'}</Td>
                <Td className="text-fg-secondary">{z.visit_count}</Td>
                <Td>{z.is_active ? 'Active' : 'Retired'}</Td>
                <Td pin="end" className="w-44">
                  <TableActions className="gap-1 whitespace-nowrap">
                    <RowAction action="edit" onClick={() => setEditing(z)} disabled={busy}>Edit</RowAction>
                    <RowAction action={z.is_active ? 'deactivate' : 'activate'}
                      disabled={busy}
                      onClick={() => update.mutate({ id: z.id, is_active: !z.is_active })}>
                      {z.is_active ? 'Retire' : 'Reactivate'}
                    </RowAction>
                    {z.visit_count === 0 && (
                      <RowAction action="delete"
                        disabled={busy}
                        title="Delete (only zones no visit has used)"
                        onClick={() => dlg.ask({
                          title: 'Delete zone', tone: 'danger',
                          message: `Delete zone “${z.name}”?`,
                          confirmLabel: 'Delete zone',
                          // A failure shows above the table, as before.
                          onConfirm: () => remove.mutate(z.id),
                        })}>
                        Delete
                      </RowAction>
                    )}
                  </TableActions>
                </Td>
              </Tr>
            ))}
          </TBody>
        </Table>
        </TableScroll>
      </Card>

      {editing && (
        <ZoneModal zone={editing === 'new' ? null : editing} onClose={() => setEditing(null)} />
      )}
    </div>
  )
}

// ── Add / edit modal ─────────────────────────────────────────────────────────

function ZoneModal({ zone, onClose }: { zone: Zone | null; onClose: () => void }) {
  const create = useCreateZone()
  const update = useUpdateZone()
  const save = zone ? update : create

  const [name, setName] = useState(zone?.name ?? '')
  const [gmp, setGmp] = useState(zone?.gmp_grade ?? false)
  const [sortOrder, setSortOrder] = useState(String(zone?.sort_order ?? 100))
  const [managers, setManagers] = useState<{ id: string; name: string; email: string }[]>(
    zone?.managers.filter((m) => m.is_active).map(({ id, name, email }) => ({ id, name, email })) ?? [],
  )
  const [supervisor, setSupervisor] = useState(zone?.supervisor_email ?? '')
  const supervisorOk = !supervisor.trim() || EMAIL_RE.test(supervisor.trim())
  const [query, setQuery] = useState('')
  const dir = useUserDirectory(query)

  const add = (u: UserBrief) => {
    if (!managers.some((m) => m.id === u.id)) {
      setManagers([...managers, { id: u.id, name: u.full_name, email: u.email }])
    }
    setQuery('')
  }

  const onSave = () => {
    const body = {
      name: name.trim(),
      gmp_grade: gmp,
      sort_order: Number.parseInt(sortOrder, 10) || 0,
      manager_ids: managers.map((m) => m.id),
      supervisor_email: supervisor.trim() || null,
    }
    if (zone) update.mutate({ id: zone.id, ...body }, { onSuccess: onClose })
    else create.mutate(body, { onSuccess: onClose })
  }

  return (
    <Modal
      open
      onClose={onClose}
      busy={save.isPending}
      title={zone ? `Edit zone — ${zone.name}` : 'Add zone'}
      // Closes by Cancel / the close button only (no Escape, no backdrop), as before.
      closeOnEscape={false}
      size="full"
      className="max-w-lg"
      footer={<>
        <Button variant="secondary" size="md" type="button" onClick={onClose} disabled={save.isPending}>Cancel</Button>
        <Button size="md" type="button" onClick={onSave} disabled={save.isPending || !name.trim() || !supervisorOk} loading={save.isPending}>
          {zone ? 'Save changes' : 'Add zone'}
        </Button>
      </>}
    >
      <div>
        {zone && (
          <p className="mt-1 text-xs text-fg-muted">
            Manager changes apply to visits submitted from now on. A visit already waiting for approval
            stays with the managers it was sent to.
          </p>
        )}

        <div className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-3">
          <label className="text-xs font-medium text-fg-secondary sm:col-span-2">Name
            <Input value={name} onChange={(e) => setName(e.target.value)} maxLength={80} className="mt-1" />
          </label>
          <label className="text-xs font-medium text-fg-secondary">Order
            <Input type="number" value={sortOrder} onChange={(e) => setSortOrder(e.target.value)} className="mt-1" />
          </label>
        </div>
        <label className="mt-3 inline-flex items-center gap-2 text-sm text-fg-secondary">
          <Checkbox checked={gmp} onChange={(e) => setGmp(e.target.checked)} />
          GMP-grade (health declaration, training / PPE at check-in, GMP reports)
        </label>

        <label className="mt-4 block text-xs font-medium text-fg-secondary">Area supervisor email
          <Input type="email" value={supervisor} onChange={(e) => setSupervisor(e.target.value)}
            maxLength={200} placeholder="e.g. supervisor@royalmilk.com" className="mt-1 w-full"
            aria-invalid={!supervisorOk} />
        </label>
        <p className={`text-2xs ${supervisorOk ? 'text-fg-muted' : 'text-danger-fg'}`}>
          {supervisorOk
            ? 'Optional. Gets a copy of the invitation emails whose template has “Copy to the area supervisor” on (VMS Admin → Email Templates).'
            : 'Please enter a valid email address, or leave it empty.'}
        </p>

        <p className="mt-4 text-xs font-medium text-fg-secondary">Zone managers</p>
        <p className="text-2xs text-fg-muted">Leave empty if visits to this zone need no approval.</p>
        <div className="mt-1 flex flex-wrap gap-1">
          {managers.map((m) => (
            <span data-chip key={m.id} title={m.email} className="inline-flex items-center gap-1 rounded-full bg-primary-50 px-2 py-0.5 text-xs text-primary-700">
              {m.name}
              <IconButton variant="subtle" size="icon-xs" onClick={() => setManagers(managers.filter((x) => x.id !== m.id))} label={`Remove ${m.name}`} icon={<X className="h-3 w-3" />} />
            </span>
          ))}
          {managers.length === 0 && <span className="text-xs text-fg-muted">None — no approval needed</span>}
        </div>
        <div className="relative mt-2">
          <Search className="absolute left-2 top-2.5 h-4 w-4 text-fg-muted" />
          <Input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Add a manager — search by name or email (≥ 2 chars)…"
            className="w-full pl-8 pr-3"
          />
        </div>
        {query.length >= 2 && (
          <Card inset className="mt-1 max-h-48 overflow-y-auto">
            {dir.isLoading && <p className="px-3 py-2 text-xs text-fg-muted">Searching…</p>}
            {!dir.isLoading && (dir.data?.items.length ?? 0) === 0 && (
              <p className="px-3 py-2 text-xs text-fg-muted">No matches.</p>
            )}
            {dir.data?.items.map((u: UserBrief) => (
              <MenuItem key={u.id} onClick={() => add(u)}
                disabled={managers.some((m) => m.id === u.id)}
                className="block border-b border-line-subtle disabled:text-fg-muted disabled:opacity-100">
                <p className="font-medium">{u.full_name}</p>
                <p className="text-xs text-fg-muted">{u.email}{u.department_name && ` · ${u.department_name}`}</p>
              </MenuItem>
            ))}
          </Card>
        )}

        {save.error && <p className="mt-3 text-xs text-danger-fg">{save.error.message}</p>}
      </div>
    </Modal>
  )
}

/** Invitations release switch (VMS phase 1) — `system_admin` only.
 *
 * One setting decides who sees the invitation feature (vms-api
 * app.services.invitations.feature_for / feature_public_open):
 *   - Off:   invisible and closed for everyone, links included;
 *   - Pilot: only the listed users create and manage invitations; the links
 *            and the check-in page work, so reception can check visitors in;
 *   - On:    everyone.
 * Visits already made from invitations stay normal visits in every mode.
 * Every save is written to the audit log with the old and new values.
 */
import { useState } from 'react'
import { CheckCircle2, Search, X } from 'lucide-react'
import { Button, Card, IconButton, Input, MenuItem, Radio } from '@uniops/shell'
import {
  useInvitationsSwitch, useSetInvitationsSwitch, useUserDirectory,
  type InvitationsMode, type InvitationsPilotUser, type UserBrief,
} from '@/services/api'

const MODES: { value: InvitationsMode; label: string; text: string }[] = [
  { value: 'off', label: 'Off',
    text: 'Nobody sees invitations: the menu entries, pages and links are hidden, and registration, QR code and check-in links do not work.' },
  { value: 'pilot', label: 'Pilot',
    text: 'Only the users listed below can create and manage invitations. The links they send work, and anyone at reception can check their visitors in.' },
  { value: 'on', label: 'On',
    text: 'Everyone can create and manage invitations.' },
]

export default function InvitationsSwitchPage() {
  const { data, isLoading, error } = useInvitationsSwitch()
  const save = useSetInvitationsSwitch()
  // null: not edited yet, show the saved values.
  const [modeDraft, setModeDraft] = useState<InvitationsMode | null>(null)
  const [usersDraft, setUsersDraft] = useState<InvitationsPilotUser[] | null>(null)
  const [query, setQuery] = useState('')
  const dir = useUserDirectory(query)

  const mode = modeDraft ?? data?.mode ?? 'off'
  const users = usersDraft ?? data?.pilot_users ?? []
  const dirty = (modeDraft !== null && modeDraft !== data?.mode)
    || (usersDraft !== null && usersDraft.map((u) => u.id).join() !== (data?.pilot_users ?? []).map((u) => u.id).join())

  const add = (u: UserBrief) => {
    if (!users.some((x) => x.id === u.id)) {
      setUsersDraft([...users, { id: u.id, name: u.full_name, email: u.email, is_active: true }])
    }
    setQuery('')
  }

  const onSave = () => save.mutate(
    { mode, pilot_user_ids: users.map((u) => u.id) },
    { onSuccess: () => { setModeDraft(null); setUsersDraft(null) } },
  )

  return (
    <div className="max-w-3xl">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h2 className="text-base font-semibold text-fg">Invitations</h2>
          <p className="mt-0.5 text-xs text-fg-muted">
            Turns the visitor invitation feature (Invite Visitors, Invitations, the registration and
            QR code links) off, on for a pilot group, or on for everyone. Visits already made from
            invitations stay normal visits in every mode. Email templates, the logo and the privacy
            notice can be prepared while it is off.
          </p>
        </div>
        <Button size="sm" icon={<CheckCircle2 className="h-4 w-4" />}
          disabled={!dirty || isLoading || save.isPending} loading={save.isPending} onClick={onSave}>
          Save
        </Button>
      </div>

      {(error ?? save.error) && (
        <p role="alert" className="mt-2 rounded-md bg-danger-soft px-3 py-2 text-xs text-danger-fg">
          {(error ?? save.error)?.message}
        </p>
      )}
      {save.isSuccess && !dirty && (
        <p className="mt-2 rounded-md bg-success-soft px-3 py-2 text-xs text-success-fg">Saved.</p>
      )}

      <Card inset className="mt-4 p-4">
        <fieldset disabled={isLoading || save.isPending}>
          <legend className="text-xs font-medium text-fg-secondary">Mode</legend>
          <div className="mt-2 space-y-2">
            {MODES.map((m) => (
              <Radio key={m.value} name="invitations-mode" value={m.value} checked={mode === m.value}
                onChange={() => setModeDraft(m.value)} className="flex"
                label={<span className="font-medium">{m.label}</span>} description={m.text} />
            ))}
          </div>
        </fieldset>
      </Card>

      <Card inset className="mt-4 p-4">
        <p className="text-xs font-medium text-fg-secondary">Pilot users</p>
        <p className="text-2xs text-fg-muted">
          Used only in Pilot mode, and kept when the mode changes. System administrators are not
          included automatically: add yourself to try it.
        </p>
        <div className="mt-2 flex flex-wrap gap-1">
          {users.map((u) => (
            <span data-chip key={u.id} title={u.email}
              className={`inline-flex items-center gap-1 rounded-full bg-primary-50 px-2 py-0.5 text-xs text-primary-700 ${u.is_active ? '' : 'line-through'}`}>
              {u.name || u.id}
              <IconButton variant="subtle" size="icon-xs" disabled={save.isPending}
                onClick={() => setUsersDraft(users.filter((x) => x.id !== u.id))}
                label={`Remove ${u.name || u.id}`} icon={<X className="h-3 w-3" />} />
            </span>
          ))}
          {users.length === 0 && <span className="text-xs text-fg-muted">Nobody yet</span>}
        </div>
        <div className="relative mt-2">
          <Search className="absolute left-2 top-2.5 h-4 w-4 text-fg-muted" />
          <Input value={query} onChange={(e) => setQuery(e.target.value)} disabled={save.isPending}
            placeholder="Add a pilot user — search by name or email (≥ 2 chars)…"
            className="w-full pl-8 pr-3" />
        </div>
        {query.length >= 2 && (
          <Card inset className="mt-1 max-h-48 overflow-y-auto">
            {dir.isLoading && <p className="px-3 py-2 text-xs text-fg-muted">Searching…</p>}
            {!dir.isLoading && (dir.data?.items.length ?? 0) === 0 && (
              <p className="px-3 py-2 text-xs text-fg-muted">No matches.</p>
            )}
            {dir.data?.items.map((u: UserBrief) => (
              <MenuItem key={u.id} onClick={() => add(u)}
                disabled={users.some((x) => x.id === u.id)}
                className="block border-b border-line-subtle disabled:text-fg-muted disabled:opacity-100">
                <p className="font-medium">{u.full_name}</p>
                <p className="text-xs text-fg-muted">{u.email}{u.department_name && ` · ${u.department_name}`}</p>
              </MenuItem>
            ))}
          </Card>
        )}
      </Card>
    </div>
  )
}

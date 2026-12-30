/** Notification contact editor (W11).
 *
 * Three email inputs. Visits to GMP / Lab automatically trigger emails to
 * the first two (PRD VMS-PR-021/022); Quality is emailed, with the Host,
 * when an invitation visitor's health declaration fails. Empty = no email
 * goes out (Quality: the Host only).
 *
 * Uses the "drafts overlay server data" pattern (no useEffect + setState)
 * to comply with React 19 strict mode.
 */
import { useState } from 'react'
import { CheckCircle2 } from 'lucide-react'
import { FormField, Input, Button, Card } from '@uniops/shell'
import {
  useNotificationContacts, useSetNotificationContacts,
} from '@/services/api'

export default function NotificationContactsPage() {
  const { data, isLoading } = useNotificationContacts()
  const save = useSetNotificationContacts()

  // `null` in a draft means "user hasn't touched this field yet" — display
  // server value. Anything else (including '') is an explicit user edit.
  const [draftTraining, setDraftTraining] = useState<string | null>(null)
  const [draftPpe, setDraftPpe]           = useState<string | null>(null)
  const [draftQuality, setDraftQuality]   = useState<string | null>(null)

  const training = draftTraining ?? data?.training_email ?? ''
  const ppe      = draftPpe ?? data?.ppe_email ?? ''
  const quality  = draftQuality ?? data?.quality_email ?? ''

  const onSave = () => {
    save.mutate({
      training_email: training.trim() || null,
      ppe_email:      ppe.trim() || null,
      quality_email:  quality.trim() || null,
    }, {
      onSuccess: () => {
        setDraftTraining(null)
        setDraftPpe(null)
        setDraftQuality(null)
      },
    })
  }

  const dirty = draftTraining !== null || draftPpe !== null || draftQuality !== null

  return (
    <div className="max-w-2xl">
      <div className="flex items-start justify-between">
        <div>
          <h2 className="text-base font-semibold text-fg">Notification Contacts</h2>
          <p className="mt-0.5 text-xs text-fg-muted">
            When a visit's access area triggers training / PPE requirements
            (PRD VMS-PR-007), VMS auto-sends an email to these addresses
            after the visit is confirmed.
          </p>
        </div>
        <Button size="sm"
          onClick={onSave}
          disabled={!dirty || save.isPending}
         
          loading={save.isPending} icon={<CheckCircle2 className="h-4 w-4" />}
        >
          Save
        </Button>
      </div>

      {save.error && (
        <p className="mt-2 rounded-md bg-danger-soft px-3 py-2 text-xs text-danger-fg">
          {save.error.message}
        </p>
      )}
      {save.isSuccess && !dirty && (
        <p className="mt-2 rounded-md bg-success-soft px-3 py-2 text-xs text-success-fg">
          Saved.
        </p>
      )}

      <Card inset className="mt-5 space-y-4 p-4">
        <FormField
          label="Training Contact email"
          hint="HR-designated. Receives a notification when a visit's access area requires food-safety training."
        >
          <Input
            type="email"
            value={training}
            onChange={(e) => setDraftTraining(e.target.value)}
            disabled={isLoading}
            placeholder="e.g. hr-training@royalmilk.com"
            className="w-full"
          />
        </FormField>
        <FormField
          label="PPE Contact email"
          hint="Janitor-designated. Receives a notification when a visit's access area requires PPE issuance."
        >
          <Input
            type="email"
            value={ppe}
            onChange={(e) => setDraftPpe(e.target.value)}
            disabled={isLoading}
            placeholder="e.g. ppe-issuance@royalmilk.com"
            className="w-full"
          />
        </FormField>
        <FormField
          label="Quality Contact email"
          hint="Emailed, with the Host, when the health declaration of a visitor from an invitation fails (name, day and area only, never the answers). Blank: the Host only."
        >
          <Input
            type="email"
            value={quality}
            onChange={(e) => setDraftQuality(e.target.value)}
            disabled={isLoading}
            placeholder="e.g. quality@royalmilk.com"
            className="w-full"
          />
        </FormField>
      </Card>

      <p className="mt-4 text-xs text-fg-muted">
        Leave a field blank to disable that channel. Emails are sent through the
        same SMTP configuration as EPMS / OA (configured in the Portal Admin Panel).
      </p>
    </div>
  )
}


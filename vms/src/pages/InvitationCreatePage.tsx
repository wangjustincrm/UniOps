import { useState } from 'react'
import { AlertCircle } from 'lucide-react'
import {
  PageTitle, PageDescription, useReplaceTab, FormField, Input, Section, Select, Textarea, Button,
  Checkbox, cardClass, TimeInput, addDaysISO,
} from '@uniops/shell'
import { vmsRoutes } from '@/app/routes'
import { HostSearch } from '@/components/HostSearch'
import { PURPOSES, areaRequirementText, zoneOptions } from '@/lib/visitOptions'
import { useAreaRules, type AccessArea, type UserBrief, type VisitPurpose } from '@/services/api'
import { useCreateInvitation } from '@/services/invitations'
import { cn, localToday } from '@/lib/utils'

/** The logged-in user as the default Host (same source as New Visit). */
function currentUser(): UserBrief | null {
  try {
    for (const key of ['vms-auth', 'portal-auth']) {
      const raw = localStorage.getItem(key)
      const u = raw ? JSON.parse(raw)?.state?.user : null
      if (u?.id) {
        return {
          id: u.id, full_name: u.full_name ?? '', email: u.email ?? '',
          department_id: u.department_id ?? null, department_name: u.department_name ?? null,
        }
      }
    }
    return null
  } catch { return null }
}

const MAX_DAYS = 31

export default function InvitationCreatePage() {
  const replaceTab = useReplaceTab(vmsRoutes)
  const [host, setHost] = useState<UserBrief | null>(() => currentUser())
  const [company, setCompany] = useState('')
  const [purpose, setPurpose] = useState<VisitPurpose>('meeting')
  const [areaPick, setArea] = useState<AccessArea>('office')
  const [startDate, setStartDate] = useState(() => localToday())
  const [endDate, setEndDate] = useState(() => localToday())
  const [arrival, setArrival] = useState('09:00')
  const [departure, setDeparture] = useState('17:00')
  const [contactName, setContactName] = useState('')
  const [contactEmail, setContactEmail] = useState('')
  const [message, setMessage] = useState('')
  const [expected, setExpected] = useState('1')
  const [ppeNeeded, setPpeNeeded] = useState(false)
  const [ppeNotes, setPpeNotes] = useState('')

  const { mutate, isPending, error } = useCreateInvitation()
  const { data: areaRules } = useAreaRules()
  const zones = zoneOptions(areaRules)
  const area = zones.some((z) => z.value === areaPick) ? areaPick : (zones[0]?.value ?? areaPick)
  const rule = areaRules?.[area]
  const areaHint = areaRequirementText(rule)

  const expectedNum = Number(expected)
  const rangeProblem =
    endDate < startDate ? 'The last day cannot be before the first day.'
    : endDate > addDaysISO(startDate, MAX_DAYS - 1) ? `An invitation can cover at most ${MAX_DAYS} days.`
    : null
  const isReady = !!host && company.trim() && contactName.trim() && contactEmail.trim()
    && startDate && endDate && arrival && !rangeProblem
    && Number.isInteger(expectedNum) && expectedNum >= 1 && expectedNum <= 200

  const submit = (e: React.FormEvent) => {
    e.preventDefault()
    if (!isReady || !host) return
    mutate(
      {
        host_id: host.id,
        company_or_event: company.trim(),
        visit_purpose: purpose,
        access_area: area,
        start_date: startDate,
        end_date: endDate,
        arrival_time: arrival,
        departure_time: departure || null,
        contact_name: contactName.trim(),
        contact_email: contactEmail.trim(),
        message: message.trim() || null,
        expected_visitors: expectedNum,
        ppe_needed: ppeNeeded,
        ppe_notes: ppeNeeded ? (ppeNotes.trim() || null) : null,
      },
      { onSuccess: (inv) => replaceTab(`/invitations/${inv.id}`) },
    )
  }

  return (
    <div className="max-w-3xl">
      <PageTitle>Invite Visitors</PageTitle>
      <PageDescription>
        Enter the visit details only. The contact gets a link by email (you get a copy) and enters
        each visitor. No manager approval is needed.
      </PageDescription>

      <form onSubmit={submit} className={cn(cardClass({ inset: true }), 'mt-6 space-y-6 p-5')}>
        <Section title="Host">
          <HostSearch selected={host} onSelect={setHost} />
        </Section>

        <Section title="Visit">
          <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
            <FormField label="Company or event *" className="md:col-span-2">
              <Input value={company} maxLength={200} onChange={(e) => setCompany(e.target.value)}
                placeholder="e.g. Acme Foods audit, or Interviews week 3" />
            </FormField>
            <FormField label="Visit purpose">
              <Select value={purpose} onChange={(e) => setPurpose(e.target.value as VisitPurpose)} className="w-full">
                {PURPOSES.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
              </Select>
            </FormField>
            <FormField label="Access zone">
              <Select value={area} onChange={(e) => setArea(e.target.value as AccessArea)} className="w-full">
                {zones.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
              </Select>
            </FormField>
          </div>
          {rule?.requires_health_declaration && (
            <p className="mt-2 flex items-start gap-1.5 text-xs text-warning-fg">
              <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              The registration form asks the health declaration questions for every visitor in this zone.
            </p>
          )}
          {areaHint && !rule?.requires_health_declaration && (
            <p className="mt-2 flex items-start gap-1.5 text-xs text-fg-muted">
              <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              {areaHint}
            </p>
          )}
        </Section>

        <Section title="Dates and times">
          <div className="grid grid-cols-1 gap-3 md:grid-cols-4">
            <FormField label="First day">
              <Input type="date" value={startDate} min={localToday()}
                onChange={(e) => { setStartDate(e.target.value); if (endDate < e.target.value) setEndDate(e.target.value) }} />
            </FormField>
            <FormField label="Last day">
              <Input type="date" value={endDate} min={startDate} onChange={(e) => setEndDate(e.target.value)} />
            </FormField>
            <FormField label="Planned arrival">
              <TimeInput value={arrival} onChange={setArrival} />
            </FormField>
            <FormField label="Planned departure">
              <TimeInput value={departure} onChange={setDeparture} />
            </FormField>
          </div>
          <p className="mt-2 text-xs text-fg-muted">
            One day, or several (for example a week of interviews). Each visitor picks the day they come.
            The link stops working after the last day.
          </p>
          {rangeProblem && <p className="mt-1 text-xs text-danger-fg">{rangeProblem}</p>}
        </Section>

        <Section title="Contact">
          <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
            <FormField label="Contact name *">
              <Input value={contactName} maxLength={200} onChange={(e) => setContactName(e.target.value)} />
            </FormField>
            <FormField label="Contact email *">
              <Input type="email" value={contactEmail} maxLength={200} onChange={(e) => setContactEmail(e.target.value)} />
            </FormField>
            <FormField label="Expected number of visitors *">
              <Input type="number" min={1} max={200} value={expected} onChange={(e) => setExpected(e.target.value)} />
            </FormField>
          </div>
          <FormField label="Message to the contact (optional)" className="mt-3">
            <Textarea value={message} maxLength={2000} rows={3} className="resize-y"
              onChange={(e) => setMessage(e.target.value)} placeholder="Shown as plain text in the email" />
          </FormField>
        </Section>

        <Section title="PPE">
          <Checkbox label="PPE is needed for this visit" checked={ppeNeeded}
            onChange={(e) => setPpeNeeded(e.target.checked)} />
          {ppeNeeded && (
            <FormField label="PPE notes (optional)" className="mt-3">
              <Input value={ppeNotes} maxLength={500} onChange={(e) => setPpeNotes(e.target.value)}
                placeholder="e.g. safety shoes, hair nets" />
            </FormField>
          )}
        </Section>

        {error && (
          <div className="flex items-center gap-2 rounded-md border border-danger-line bg-danger-soft px-3 py-2 text-sm text-danger-fg">
            <AlertCircle className="h-4 w-4" />
            {error.message}
          </div>
        )}

        <div className="flex justify-end gap-2 pt-2">
          <Button variant="secondary" size="md" type="button" onClick={() => replaceTab('/invitations')}>
            Cancel
          </Button>
          <Button size="md" type="submit" disabled={!isReady || isPending} loading={isPending}>
            Create and send invitation
          </Button>
        </div>
      </form>
    </div>
  )
}

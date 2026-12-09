/**
 * Investigating an incident: what was found, and what caused it.
 *
 * HSE requires an investigation on every injury and every equipment-damage
 * incident, and neither can be closed until HSE has reviewed it. The backend has
 * held the fields since Phase 1 started; this is the screen that fills them.
 *
 * Causes are edited as a set rather than one at a time, because that is how the
 * API replaces them and because a half-saved cause list reads as an investigation
 * that found less than it did. Each cause keeps a snapshot of its wording: the
 * vocabulary gets relabelled over the years, and a signed investigation has to
 * keep reading the way it was signed.
 */
import { useEffect, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTabTitle } from '@uniops/shell'
import { api, ApiError } from '@/lib/api'
import {
  LoadFailedNote, PageHeader, SectionTitle,
} from '@/components/ui'
import { ehsRoutes } from '@/app/routes'
import { PersonPicker, EMPTY_PERSON, type PersonValue } from '@/components/PersonPicker'
import { SignaturePad } from '@/components/SignaturePad'
import { InjuryDetailFields, type VitalsReading } from '@/components/InjuryDetail'
import { VocabularyMultiSelect, VocabularySelect, type VocabItem } from '@/components/VocabularyPicker'
import { useMyProfile } from '@/hooks/useMyProfile'
import { useEhsAuth } from '@/store/auth'
import {
  CausesEditor, causesPayload, spendActionDrafts, unfinishedAction, type CauseDraft,
} from '@/components/CausesEditor'
import { ProductionChronology, EMPTY_CHRONOLOGY, type Chronology } from '@/components/ProductionChronology'

interface Why { question: string; answer: string }
const NO_WHY: Why = { question: '', answer: '' }

interface Investigation {
  id: string
  investigator_id: string | null
  investigator_name: string | null
  supporting_investigator_ids: string[]
  identified_hazard_ids: string[]
  ppe_that_could_prevent: string[]
  sequence_of_events: string | null
  root_cause_narrative: string | null
  five_whys?: Why[]
  production_chronology?: Chronology
  completed_at: string | null
  signed_by_name: string | null
}

interface Medical {
  supervisor_id: string | null; supervisor_name: string | null
  /** Superseded by the injured person's nature of injury, which is a list.
   *  Still read so an older record keeps showing what was typed into it. */
  type_of_injury: string | null
  assessed_at_text: string | null; signs_symptoms: string | null
  allergies: string | null; medicines: string | null
  past_medical_history: string | null; last_meal: string | null
  events_prior: string | null; general_comments: string | null
  vitals_at_text: string | null; pulse: string | null; respirations: string | null
  blood_pressure: string | null; pain_level: number | null
  pain_location: string | null; vitals_other: string | null
  timeline: { time: string; event: string }[]
  vitals_series: VitalsReading[]
}

type Cause = CauseDraft

interface CauseTree {
  incident_no: string
  immediate: Cause[]
  root: Cause[]
}

const inputClass =
  'min-h-[44px] w-full rounded-lg border border-neutral-300 bg-white px-3 text-sm ' +
  'focus:border-primary-400 focus:outline-none'

function Field({ label, help, children }: {
  label: string; help?: string; children: React.ReactNode
}) {
  return (
    <div className="mb-4">
      <label className="mb-1 block text-sm font-medium text-neutral-800">{label}</label>
      {help && <p className="mb-1.5 text-xs text-neutral-500">{help}</p>}
      {children}
    </div>
  )
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="mb-6 rounded-xl border border-neutral-200 bg-white p-4">
      <SectionTitle className="mb-3">{title}</SectionTitle>
      {children}
    </section>
  )
}

export default function InvestigationPage() {
  const { id = '' } = useParams()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const profile = useMyProfile()
  const me = useEhsAuth((st) => st.user)

  const incident = useQuery({
    queryKey: ['incident', id],
    queryFn: () => api.get<{
      incident_no: string; title: string; form_kind: string
      status: string; hse_reviewed_at: string | null
      batch_code?: string | null
      needs_five_whys?: boolean
      food_safety_near_miss?: boolean
      persons: {
        id: string; role: string; person_name: string
        body_part_id: string | null; body_part_label: string | null
        nature_of_injury_id: string | null; nature_of_injury_label: string | null
      }[]
    }>(`/api/v1/incidents/${id}`),
  })
  const injuredPerson = incident.data?.persons?.find((p) => p.role === 'injured') ?? null
  const existing = useQuery({
    queryKey: ['incident', id, 'investigation'],
    queryFn: () => api.get<Investigation | null>(`/api/v1/incidents/${id}/investigation`),
  })
  // 403 for anyone without ehs.incident.medical.read — the section simply does
  // not render for them rather than showing an error they cannot act on.
  const medical = useQuery({
    queryKey: ['incident', id, 'medical'],
    queryFn: () => api.get<Medical | null>(`/api/v1/incidents/${id}/medical`),
    enabled: Boolean(id),
    retry: false,
  })

  const tree = useQuery({
    queryKey: ['incident', id, 'causes'],
    queryFn: () => api.get<CauseTree>(`/api/v1/incidents/${id}/cause-tree`),
  })

  useTabTitle(ehsRoutes, incident.data ? `${incident.data.incident_no} · Investigation` : undefined)

  const [lead, setLead] = useState<PersonValue>(EMPTY_PERSON)
  const [hazards, setHazards] = useState<string[]>([])
  const [ppe, setPpe] = useState<string[]>([])
  const [sequence, setSequence] = useState('')
  const [narrative, setNarrative] = useState('')
  // UAT 13: the Production Chronology, on a food-safety near miss.
  const [chronology, setChronology] = useState<Chronology>(EMPTY_CHRONOLOGY)
  // Once somebody opens or folds the 5 Whys, it stays as they left it.
  const [whysOpen, setWhysOpen] = useState<boolean | null>(null)
  const [whys, setWhys] = useState<Why[]>(() => [0, 1, 2, 3, 4].map(() => ({ ...NO_WHY })))
  const [causes, setCauses] = useState<Cause[]>([])
  const [signature, setSignature] = useState<string | null>(null)
  const [med, setMed] = useState<Partial<Medical>>({ timeline: [] })
  // What was recorded about the injury itself, which lives on the injured
  // person rather than in Section B. Seeded from the report and corrected
  // here — see the note on the PATCH above.
  const [bodyPart, setBodyPart] = useState<VocabItem | null>(null)
  const [natureOfInjury, setNatureOfInjury] = useState<VocabItem | null>(null)
  const [error, setError] = useState<string | null>(null)

  // Load once. Re-running on every fetch would discard edits the moment a
  // background refetch resolved.
  const [loaded, setLoaded] = useState(false)
  // Seeded from what the reporter recorded, so opening the investigation and
  // saving it without touching these does not wipe them. Runs once per load:
  // once somebody has changed a picker, the record is not re-read over it.
  const [injurySeeded, setInjurySeeded] = useState(false)
  useEffect(() => {
    if (injurySeeded || !injuredPerson) return
    if (injuredPerson.body_part_id) {
      setBodyPart({ id: injuredPerson.body_part_id,
                    label: injuredPerson.body_part_label ?? '' } as VocabItem)
    }
    if (injuredPerson.nature_of_injury_id) {
      setNatureOfInjury({ id: injuredPerson.nature_of_injury_id,
                          label: injuredPerson.nature_of_injury_label ?? '' } as VocabItem)
    }
    setInjurySeeded(true)
  }, [injurySeeded, injuredPerson])

  // ★ Review (uniops-8b): the load waited for the investigation and its causes
  // but not for Section B. On a cold load /medical often answered last, after
  // `loaded` was set, and its data never reached the form — which still showed
  // the section, empty, and saving wrote every PHIPA field (vitals, allergies,
  // what was done) as null. Now the form waits for it as for the others. A 403
  // is no permission, and the section is simply not there; any other failure
  // stops the page like theirs does.
  const wantsMedical = incident.data?.form_kind === 'medical'
  const medicalDenied = medical.isError && (medical.error as ApiError)?.status === 403
  const medicalFailed = wantsMedical && medical.isError && !medicalDenied
  useEffect(() => {
    if (loaded || existing.isLoading || tree.isLoading || existing.isError || tree.isError) return
    if (incident.isLoading || (wantsMedical && (medical.isLoading || medicalFailed))) return
    const inv = existing.data
    if (inv) {
      setLead(inv.investigator_id
        ? { userId: inv.investigator_id, name: inv.investigator_name ?? '',
            externalCompany: null, departmentId: null, departmentName: null }
        : EMPTY_PERSON)
      setHazards(inv.identified_hazard_ids ?? [])
      setPpe(inv.ppe_that_could_prevent ?? [])
      setSequence(inv.sequence_of_events ?? '')
      setNarrative(inv.root_cause_narrative ?? '')
      setWhys([0, 1, 2, 3, 4].map((i) => ({ ...NO_WHY, ...(inv.five_whys?.[i] ?? {}) })))
      setChronology({ ...EMPTY_CHRONOLOGY, ...(inv.production_chronology ?? {}) })
    } else if (me) {
      // ★ Round 7: "when clicking on the start the investigation button, the
      // lead investigator should default to who ever is logged in." Only when
      // it is being started: a default is offered once, and whoever saved an
      // investigation with another lead — or none — keeps what they saved.
      setLead({ userId: me.id, name: me.full_name ?? '', externalCompany: null,
                departmentId: null, departmentName: null })
    }
    const t = tree.data
    if (t) setCauses([...(t.immediate ?? []), ...(t.root ?? [])])
    if (medical.data) setMed({ ...medical.data, timeline: medical.data.timeline ?? [] })
    setLoaded(true)
  }, [loaded, existing.isLoading, existing.data, tree.isLoading, tree.data,
      incident.isLoading, wantsMedical, medical.isLoading, medical.data, medicalFailed])

  // Section B is filled only where there was an injury, and only by someone the
  // medical permission covers — the query 403s for everyone else, and the
  // section then simply is not there.
  const showMedical = wantsMedical && medical.isSuccess

  // Round 12, INC-04: the incident's batch code, edited here as well.
  const [batchCode, setBatchCode] = useState<string | null>(null)
  const batchShown = batchCode ?? incident.data?.batch_code ?? ''
  const needsWhys = Boolean(incident.data?.needs_five_whys)
  const foodSafety = Boolean(incident.data?.food_safety_near_miss)
  const whysMissing = needsWhys ? whys.filter((w) => !w.answer.trim()).length : 0

  const save = useMutation({
    mutationFn: async (opts: { sign: boolean }) => {
      if (batchCode !== null && batchCode.trim() !== (incident.data?.batch_code ?? '')) {
        await api.patch(`/api/v1/incidents/${id}`, { batch_code: batchCode.trim() || null })
      }
      await api.put(`/api/v1/incidents/${id}/investigation`, {
        investigator_id: lead.userId,
        supporting_investigator_ids: [],
        identified_hazard_ids: hazards,
        ppe_that_could_prevent: ppe,
        sequence_of_events: sequence || null,
        root_cause_narrative: narrative || null,
        five_whys: whys,
        // Only where it is shown, so saving another investigation leaves it alone.
        ...(foodSafety ? { production_chronology: chronology } : {}),
      })
      await api.put(`/api/v1/incidents/${id}/causes`, {
        // ★ Through the shared serialiser, which now also carries the priority
        // and type of control — round 5's TC-04, the inline form matching the
        // "Raise a corrective action" dialog — and the draft is spent the moment
        // the call returns, for the reason `spendActionDrafts` gives.
        causes: causesPayload(causes),
      })
      setCauses(spendActionDrafts)
      if (showMedical) {
        // Built field by field rather than spread from what the GET returned:
        // the response carries its own id, incident id and recorded-by name,
        // and the endpoint now refuses fields it does not recognise — which
        // is the protection that stops a misspelled key reading as "cleared".
        await api.put(`/api/v1/incidents/${id}/medical`, {
          supervisor_id: med.supervisor_id ?? null,
          supervisor_name: med.supervisor_name ?? null,
          type_of_injury: med.type_of_injury ?? null,
          assessed_at_text: med.assessed_at_text ?? null,
          signs_symptoms: med.signs_symptoms ?? null,
          allergies: med.allergies ?? null,
          medicines: med.medicines ?? null,
          past_medical_history: med.past_medical_history ?? null,
          last_meal: med.last_meal ?? null,
          events_prior: med.events_prior ?? null,
          general_comments: med.general_comments ?? null,
          vitals_at_text: med.vitals_at_text ?? null,
          pulse: med.pulse ?? null,
          respirations: med.respirations ?? null,
          blood_pressure: med.blood_pressure ?? null,
          pain_level: med.pain_level ?? null,
          pain_location: med.pain_location ?? null,
          vitals_other: med.vitals_other ?? null,
          timeline: (med.timeline ?? []).filter((t) => t.time || t.event),
          vitals_series: med.vitals_series ?? [],
        })
      }
      if (showMedical && injuredPerson && (bodyPart || natureOfInjury)) {
        // The reporter names the body part from memory, often within minutes.
        // Whoever assesses the injury is who knows, and that is this step.
        await api.patch(`/api/v1/incidents/${id}/persons/${injuredPerson.id}`, {
          body_part_id: bodyPart?.id ?? null,
          body_part_label: bodyPart?.label ?? null,
          nature_of_injury_id: natureOfInjury?.id ?? null,
          nature_of_injury_label: natureOfInjury?.label ?? null,
        })
      }
      if (opts.sign && signature) {
        await api.post(`/api/v1/incidents/${id}/investigation/sign`, { signature })
      }
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['incident', id] })
      navigate(`/incidents/${id}`)
    },
    onError: (e: unknown) => setError(e instanceof ApiError ? e.message : String(e)),
  })

  // ★ UAT 22 (c21-clock): a signed investigation is opened again on purpose,
  // with its own button: the time until it is signed again is added to the
  // investigation time (unless HSE had reviewed the incident), and the
  // reopening goes on the incident's Timeline.
  const reopen = useMutation({
    mutationFn: () => api.post(`/api/v1/incidents/${id}/investigation/reopen`, {}),
    onSuccess: () => {
      setError(null)
      queryClient.invalidateQueries({ queryKey: ['incident', id] })
      queryClient.invalidateQueries({ queryKey: ['incidents'] })
    },
    onError: (e: unknown) => setError(e instanceof ApiError ? e.message : String(e)),
  })

  if (incident.isLoading || existing.isLoading) {
    return <p className="p-4 text-sm text-neutral-500">Loading…</p>
  }
  // ★ Raised in review by uniops-55: a failed read of the investigation or its
  // causes came back as no data, which this page took for a new one — the
  // lead set to whoever opened it and every box empty — and saving would
  // have written that over what was there. So a failure stops the page.
  if (existing.isError || tree.isError || medicalFailed) {
    return (
      <div className="p-4">
        <LoadFailedNote what={existing.isError ? 'The investigation'
          : tree.isError ? 'Its causes' : 'The medical record (Section B)'} />
        <p className="mt-2 text-sm text-neutral-600">
          Nothing can be edited until it loads, so nothing already recorded is overwritten.
          Reload the page to try again.
        </p>
      </div>
    )
  }
  if (incident.isError) {
    return <p className="p-4 text-sm text-danger-700">{(incident.error as ApiError).message}</p>
  }
  // Until everything the form is seeded from has arrived, there is no form:
  // the causes or Section B arriving after it was shown were never filled in,
  // and saving wrote them back empty.
  if (!loaded) {
    return <p className="p-4 text-sm text-neutral-500">Loading…</p>
  }

  const causeRows = (type: 'immediate' | 'root', vocabulary: string, help: string,
                     withCompletion = false) => (
    <CausesEditor type={type} vocabulary={vocabulary} help={help}
                  causes={causes} onChange={setCauses}
                  savedWith="the investigation" withCompletion={withCompletion} />
  )
  // ★ UAT 13: on a food-safety near miss "move the immediate causes up above
  // the 5 whys section", each with the department that completed the work and
  // the date.
  const immediateCauses = (
    <Section title="Immediate causes">
      {causeRows('immediate', 'immediate_cause',
                 foodSafety
                   ? 'The conditions present at the time — what you could see — and, for each, the area that completed the work and when.'
                   : 'The conditions present at the time — what you could see.',
                 foodSafety)}
    </Section>
  )


  const rootCount = causes.filter((c) => c.cause_type === 'root' && c.label.trim()).length
  // ★ UAT 22: "when an incident is closed, make all the data in the form read
  // only." And a signed investigation is read only until it is reopened.
  const closed = incident.data?.status === 'closed'
  const signed = Boolean(existing.data?.completed_at)
  const locked = closed || signed

  return (
    <div className="p-4 pb-24">
      <header className="mb-4">
        <p className="font-mono text-xs text-neutral-500">{incident.data?.incident_no}</p>
      <PageHeader title="Investigation" />
        <p className="mt-0.5 text-sm text-neutral-600">{incident.data?.title}</p>
      </header>

      {closed ? (
        <p className="mb-4 rounded-lg bg-neutral-100 px-3 py-2 text-xs text-neutral-700">
          {incident.data?.incident_no} is closed, so its investigation is read only. HSE reopens
          the incident to change it.
        </p>
      ) : existing.data?.completed_at ? (
        <div className="mb-4 rounded-lg bg-primary-50 px-3 py-2 text-xs text-primary-800">
          <p>
            Signed off by {existing.data.signed_by_name ?? 'the investigator'}. To change it, reopen
            the investigation: the incident goes back under investigation, the reopening goes on
            its Timeline, and {incident.data?.hse_reviewed_at
              ? 'as HSE has reviewed the incident, the time until it is signed again is not added to the investigation time.'
              : 'the time until it is signed again is added to the investigation time.'}
          </p>
          <button type="button" disabled={reopen.isPending}
                  onClick={() => { if (!reopen.isPending) reopen.mutate() }}
                  className="mt-2 min-h-[40px] rounded-lg border border-primary-300 bg-white px-3 text-sm font-semibold text-primary-700 disabled:opacity-50">
            {reopen.isPending ? 'Reopening…' : 'Reopen the investigation'}
          </button>
        </div>
      ) : (
        // Round 12, Q6: "An investigation is outstanding until it is signed off."
        <p className="mb-4 rounded-lg bg-warning-50 px-3 py-2 text-xs text-warning-800">
          Outstanding until it is signed off. Save keeps your work; Save and sign completes it.
        </p>
      )}

      {/* Read only while closed or signed: every field and button inside is
          disabled by the fieldset. */}
      <fieldset disabled={locked} className="m-0 min-w-0 border-0 p-0">
      {/* ★ UAT 13: "move the product batch code to beside the lead
          investigator field" (injury) and "put the product batch code on the
          same line as the lead investigator" (near miss). */}
      <Section title="Who investigated">
        <div className="grid gap-x-3 sm:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
          <Field label="Lead investigator">
            <PersonPicker value={lead} onChange={setLead} />
          </Field>
          <Field label="Product batch code" help="The same field as on the report.">
            <input className={inputClass} value={batchShown}
                   onChange={(e) => setBatchCode(e.target.value)} />
          </Field>
        </div>
      </Section>

      <Section title="What was found">
        {/* ★ UAT 14: "on all investigation forms place the 'hazards
            identified' and the 'ppe that could have prevented this' side by
            side." On a near miss there is no PPE question, so hazards keep the
            whole line. */}
        <div className={incident.data?.form_kind !== 'near_miss' ? 'grid gap-x-3 sm:grid-cols-2' : ''}>
          <Field label="Hazards identified"
                 help="From your hazard list. These are what trend reports group by.">
            <VocabularyMultiSelect vocabulary="hazard" value={hazards} onChange={setHazards}
                                   placeholder="Search hazards…" />
          </Field>
          {/* Round 12, INC-05: not on a near miss — nobody was hurt. What an
              older near miss recorded is kept and still saved. */}
          {incident.data?.form_kind !== 'near_miss' && (
            <Field label="PPE that could have prevented this">
              <VocabularyMultiSelect vocabulary="ppe" value={ppe} onChange={setPpe}
                                     placeholder="Search PPE…" />
            </Field>
          )}
        </div>
        <Field
          label="What happened"
          help="Before, during and after — including equipment, materials and environmental conditions."
        >
          <textarea rows={5} value={sequence} onChange={(e) => setSequence(e.target.value)}
                    className={`${inputClass} py-2`} />
        </Field>
        {/* ★ UAT 13: "Title it Production Chronology and add it just under the
            What happened field" — food safety near misses only. */}
        {foodSafety && <ProductionChronology value={chronology} onChange={setChronology} />}
      </Section>

      {/* ★ Round 12, INC-15/16 and Q8: "the 5 why technique … any items
          categorized as food safety would require it." */}
      {foodSafety && immediateCauses}

      {/* ★ UAT 13: "minimize the 5 whys section but let it be expanded if
          required." Open where food safety requires it or answers are already
          in; folded otherwise. */}
      <details open={whysOpen ?? (needsWhys || whys.some((w) => w.question.trim() || w.answer.trim()))}
               onToggle={(e) => setWhysOpen(e.currentTarget.open)}
               className="mb-6 rounded-xl border border-neutral-200 bg-white p-4">
        <summary className="cursor-pointer text-sm font-semibold text-neutral-800">
          5 Whys{needsWhys ? ' — required for food safety' : ' — optional'}
        </summary>
        <div className="mt-3">
        <p className="mb-2 text-xs text-neutral-600">
          Ask why it happened, then why that happened, and keep going until you reach the cause
          that, fixed, stops it happening again.{' '}
          {needsWhys
            ? <b className="text-neutral-800">Required for food safety: all five are answered before it is signed off.</b>
            : 'Optional here.'}
        </p>
        {/* ★ UAT 13, TC-06: "add a field under the why question to allow for
            the answer to be entered." Each step is the question asked, and the
            answer under it; the next question usually starts from that answer. */}
        <ol className="flex flex-col gap-3">
          {whys.map((w, i) => (
            <li key={i} className="rounded-lg border border-neutral-200 p-3">
              <label className="block text-xs font-medium text-neutral-700">
                Why {i + 1} — the question
                <input className={`${inputClass} mt-1`} value={w.question}
                       placeholder={i === 0 ? 'Why did it happen?' : 'Why did that happen?'}
                       onChange={(e) => setWhys((all) => all.map((x, j) => (j === i ? { ...x, question: e.target.value } : x)))} />
              </label>
              <label className="mt-2 block text-xs font-medium text-neutral-700">
                Answer
                <textarea rows={2} className={`${inputClass} mt-1 py-2`} value={w.answer}
                          onChange={(e) => setWhys((all) => all.map((x, j) => (j === i ? { ...x, answer: e.target.value } : x)))} />
              </label>
            </li>
          ))}
        </ol>
        </div>
      </details>

      {!foodSafety && immediateCauses}

      <Section title="Root causes">
        {/* ★ UAT 17: "move the 'Root cause narrative' up to the top of the
            'Root causes' section". */}
        <div className="mb-3">
          <Field label="Root cause narrative">
            <textarea rows={4} value={narrative} onChange={(e) => setNarrative(e.target.value)}
                      className={`${inputClass} py-2`} />
          </Field>
        </div>
        {causeRows('root', 'root_cause',
                   'Why those conditions existed. Each root cause should end up with a corrective action against it.')}
        {rootCount === 0 && (
          <p className="rounded-lg bg-warning-50 px-3 py-2 text-xs text-warning-700">
            No root cause recorded. An auditor reads an investigation without one as unfinished.
          </p>
        )}
      </Section>

      {showMedical && (
        <details open className="mb-6 rounded-xl border border-neutral-200 bg-white p-4">
          <summary className="cursor-pointer text-sm font-semibold text-neutral-800">
            Section B — injury detail (required by WSIB)
          </summary>
          <div className="mt-3">
          <Field label="Supervisor"
                 help="The follow-up goes to this person, so it has to be a name the system knows.">
            <PersonPicker
              value={med.supervisor_id || med.supervisor_name
                ? { ...EMPTY_PERSON, userId: med.supervisor_id ?? null,
                    name: med.supervisor_name ?? '' }
                : EMPTY_PERSON}
              onChange={(v) => setMed({
                ...med, supervisor_id: v.userId, supervisor_name: v.name || null })}
              allowExternal={false}
            />
          </Field>

          {/* Recorded against the injured person, not Section B: the injury
              register and WSIB Form 7 both read them from there, and a second
              copy typed here would be a second answer to the same question.
              Free text until now, which is why the body-part figure could not
              be grouped. */}
          <div className="grid gap-2 sm:grid-cols-2">
            <Field label="What part of the body?">
              <VocabularySelect vocabulary="body_part" value={bodyPart?.id ?? null}
                                onChange={setBodyPart} />
            </Field>
            <Field label="What kind of injury?">
              <VocabularySelect vocabulary="nature_of_injury"
                                value={natureOfInjury?.id ?? null}
                                onChange={setNatureOfInjury} />
            </Field>
          </div>

          {med.type_of_injury && (
            <p className="mb-2 rounded-lg bg-neutral-50 px-3 py-2 text-xs text-neutral-600">
              Typed on this record before these became lists:
              <span className="font-medium"> {med.type_of_injury}</span>
            </p>
          )}

          <InjuryDetailFields value={med} onChange={setMed} />
          </div>
        </details>
      )}

      <Section title="Sign off">
        <SignaturePad value={signature} onChange={setSignature}
                      savedSignature={profile.data?.signature_image ?? null}
                      label="Sign to complete the investigation" />
      </Section>

      </fieldset>

      {whysMissing > 0 && !locked && (
        <p className="mt-2 text-xs text-warning-800">
          {whysMissing} of the five whys still to answer before this can be signed off.
        </p>
      )}
      {error && (
        <p className="mb-3 rounded-lg bg-danger-50 px-3 py-2 text-sm text-danger-700">{error}</p>
      )}

      {unfinishedAction(causes) && (
        <p className="mb-2 rounded-lg bg-warning-50 px-3 py-2 text-xs text-warning-700">
          A corrective action above is not finished. Choose its root cause, then fill in what it
          is, who owns it and when it is due, or press Not now.
        </p>
      )}
      <div className="flex gap-2">
        <button
          type="button"
          onClick={() => navigate(`/incidents/${id}`)}
          className="min-h-[44px] flex-1 rounded-lg border border-neutral-300 px-4 text-sm font-medium text-neutral-700"
        >
          {locked ? 'Back to the incident' : 'Cancel'}
        </button>
        {!locked && (<>
        <button
          type="button"
          disabled={save.isPending || unfinishedAction(causes)}
          onClick={() => { setError(null); save.mutate({ sign: false }) }}
          className="min-h-[44px] flex-1 rounded-lg border border-neutral-300 px-4 text-sm font-medium text-neutral-700 disabled:opacity-50"
        >
          Save
        </button>
        <button
          type="button"
          disabled={save.isPending || !signature || unfinishedAction(causes) || whysMissing > 0}
          onClick={() => { setError(null); save.mutate({ sign: true }) }}
          className="min-h-[44px] flex-[1.4] rounded-lg bg-primary-600 px-4 text-sm font-semibold text-white disabled:opacity-50"
        >
          {save.isPending ? 'Saving…' : 'Save and sign'}
        </button>
        </>)}
      </div>
    </div>
  )
}

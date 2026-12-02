import { useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { FileText, History, Printer } from 'lucide-react'
import {
  Alert, Badge, Button, Card, Checkbox, ConfirmDialog, DescriptionList, FileInput, FormField, Input, LoadingState, Modal,
  PageHeader, Radio, Section, Segmented, Select, Textarea,
} from '@uniops/shell'
import { formatDate, formatDateTime, todayISO } from '@/lib/utils'
import {
  type Answers, CLOSED_HOW_LABEL, EVENT_LABEL, type EmployeeHit, type FormDefinition, OUTCOME_LABEL, REASON_LABEL,
  type ReviewDetail, type RoundDetail, cycleApi, perfApi, useReview, useReviewAction,
} from '@/lib/performance'
import { useQueryClient } from '@tanstack/react-query'
import { ReviewStatus, StageBadge } from './components/StageBadge'
import { EmployeePicker } from './components/EmployeePicker'

export default function ReviewPage() {
  const { id } = useParams()
  const { data: r, isLoading, error } = useReview(id)
  const [seq, setSeq] = useState<number | null>(null)
  if (isLoading) return <LoadingState />
  if (error || !r) return <Alert tone="danger">{(error as Error)?.message ?? 'Review not found'}</Alert>
  const asEmployee = r.my_roles.includes('employee')
  const open = r.rounds.find((x) => !['closed', 'withdrawn', 'waiting'].includes(x.stage))
  // The employee lands on the latest checkpoint they can see (the one just
  // shared or acknowledged), not on a later one still being written.
  const current = asEmployee
    ? [...r.rounds].reverse().find((x) => x.answers !== null) ?? open ?? r.rounds[0]
    : open ?? r.rounds[r.rounds.length - 1]
  const shown = r.rounds.find((x) => x.seq === (seq ?? current?.seq)) ?? current
  return (
    <>
      <PageHeader
        title={<span>{r.employee_name} <span className="font-mono text-sm font-normal text-fg-muted">{r.number}</span></span>}
        meta={<ReviewStatus row={r} />}
        description={`${r.type === 'probation' ? 'Probation review' : 'Performance review'} · ${r.form.name}`}
        actions={<HeaderActions r={r} />}
      />
      {r.status === 'withdrawn' && <Alert tone="neutral" className="mb-4">Withdrawn: {r.withdrawn_reason}</Alert>}
      {r.reviewer_inactive && (
        <Alert tone="warning" className="mb-4">
          {r.reviewer_name}'s UniOps sign-in is inactive, so nobody can do their step. Change the reviewer, or choose yourself to take it over.
        </Alert>
      )}
      <Card className="mb-4 p-4">
        <DescriptionList columns={4} items={[
          { label: 'Employee', value: `${r.employee_name} (${r.employee_number})` },
          { label: 'Job title', value: r.job_title },
          { label: 'Department', value: r.department_name },
          { label: 'Hire date', value: r.hire_date ? formatDate(r.hire_date) : null },
          { label: 'Reviewer', value: r.entered_by_hr ? `${r.reviewer_name ?? '—'} (no sign-in: entered by HR)` : r.reviewer_name },
          { label: 'Start date', value: `${formatDate(r.start_date)}${r.reason ? ` · ${REASON_LABEL[r.reason]}` : ''}` },
          { label: 'Waiting on', value: r.waiting_on },
          { label: 'Outcome', value: r.outcome ? `${OUTCOME_LABEL[r.outcome]}${r.extended_to ? ` to ${formatDate(r.extended_to)}` : ''}` : null },
        ]} />
      </Card>

      {r.rounds.length > 1 && (
        <div className="mb-3 flex flex-wrap items-center gap-3">
          <Segmented size="md" value={String(shown.seq)} onChange={(k) => setSeq(Number(k))}
            items={r.rounds.map((x) => ({ key: String(x.seq), label: `${x.label}` }))} />
          <span className="flex flex-wrap gap-2 text-xs text-fg-muted">
            {r.rounds.map((x) => <span key={x.seq} className="inline-flex items-center gap-1">{x.label} due {formatDate(x.due_date)} <StageBadge stage={x.stage} /></span>)}
          </span>
        </div>
      )}

      {r.semi_annual && <SemiAnnual r={r} />}

      <RoundPanel key={`${r.id}-${shown.seq}`} r={r} rnd={shown} />

      {r.type === 'probation' && !asEmployee && <OutcomePanel r={r} />}

      <div className="mt-6 grid gap-6 lg:grid-cols-2">
        <Notes r={r} />
        {!asEmployee && <Activity r={r} />}
      </div>
    </>
  )
}

// ── Header ───────────────────────────────────────────────────────────────────

function HeaderActions({ r }: { r: ReviewDetail }) {
  const navigate = useNavigate()
  const action = useReviewAction()
  const [withdrawing, setWithdrawing] = useState(false)
  const [reassigning, setReassigning] = useState(false)
  const isHr = r.my_roles.includes('hr')
  const open = r.status === 'open' || r.status === 'awaiting_hr'
  return (
    <div className="flex flex-wrap gap-2">
      <Button variant="secondary" size="md" disabled={action.isPending}
        onClick={() => action.mutate(() => perfApi.pdf(r.id))}><Printer className="h-4 w-4" />PDF</Button>
      {r.can_view_history && (
        <Button variant="secondary" size="md" onClick={() => navigate(`/performance/employees/${r.employee_id}`)}>
          <History className="h-4 w-4" />History
        </Button>
      )}
      {r.entered_by_hr && isHr && open && (
        <Button variant="secondary" size="md" disabled={action.isPending}
          onClick={() => action.mutate(() => perfApi.pdf(r.id, true))}><FileText className="h-4 w-4" />Blank form for the reviewer</Button>
      )}
      {isHr && r.status === 'open' && <Button variant="secondary" size="md" onClick={() => setReassigning(true)}>Change reviewer</Button>}
      {isHr && open && <Button variant="secondary" size="md" onClick={() => setWithdrawing(true)}>Withdraw</Button>}
      {withdrawing && <ReasonModal title="Withdraw review" confirm="Withdraw" onClose={() => setWithdrawing(false)}
        onConfirm={(reason) => perfApi.withdraw(r.id, reason)} />}
      {reassigning && <Reassign r={r} onClose={() => setReassigning(false)} />}
      {action.error && <span className="text-sm text-danger-fg">{(action.error as Error).message}</span>}
    </div>
  )
}

function ReasonModal({ title, confirm, onClose, onConfirm }: {
  title: string; confirm: string; onClose: () => void; onConfirm: (reason: string) => Promise<unknown>
}) {
  const action = useReviewAction()
  const [reason, setReason] = useState('')
  return (
    <Modal open onClose={onClose} busy={action.isPending} title={title}
      footer={<>
        <Button variant="secondary" size="md" onClick={onClose} disabled={action.isPending}>Cancel</Button>
        <Button size="md" disabled={!reason.trim() || action.isPending}
          onClick={() => action.mutate(() => onConfirm(reason), { onSuccess: onClose })}>{confirm}</Button>
      </>}>
      <FormField label="Reason" required><Textarea className="w-full" rows={3} value={reason} onChange={(e) => setReason(e.target.value)} /></FormField>
      {action.error && <Alert tone="danger" className="mt-3">{(action.error as Error).message}</Alert>}
    </Modal>
  )
}

function Reassign({ r, onClose }: { r: ReviewDetail; onClose: () => void }) {
  const action = useReviewAction()
  const [who, setWho] = useState<EmployeeHit | null>(null)
  const [reason, setReason] = useState('')
  return (
    <Modal open onClose={onClose} busy={action.isPending} title="Change reviewer" description={`Now: ${r.reviewer_name ?? '—'}`}
      footer={<>
        <Button variant="secondary" size="md" onClick={onClose} disabled={action.isPending}>Cancel</Button>
        <Button size="md" disabled={!who || !reason.trim() || action.isPending}
          onClick={() => action.mutate(() => perfApi.reassign(r.id, who!.id, reason), { onSuccess: onClose })}>Change reviewer</Button>
      </>}>
      <div className="space-y-3">
        <FormField label="New reviewer" required><EmployeePicker value={who} onChange={setWho} /></FormField>
        <FormField label="Reason" required><Textarea className="w-full" rows={2} value={reason} onChange={(e) => setReason(e.target.value)} /></FormField>
        <p className="text-xs text-fg-muted">What the previous reviewer wrote stays as it is. Their open task moves to the new reviewer.</p>
        {action.error && <Alert tone="danger">{(action.error as Error).message}</Alert>}
      </div>
    </Modal>
  )
}

// ── One checkpoint ───────────────────────────────────────────────────────────

function RoundPanel({ r, rnd }: { r: ReviewDetail; rnd: RoundDetail }) {
  const asEmployee = r.my_roles.includes('employee')
  const editing = r.can_assess && rnd.stage === 'assessment' && r.status === 'open'
  return (
    <Card className="p-4">
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <h2 className="text-base font-semibold text-fg">{r.rounds.length > 1 ? `${rnd.label} review` : 'Review'}</h2>
        <StageBadge stage={rnd.stage} />
        <span className="text-xs text-fg-muted">Due {formatDate(rnd.due_date)}</span>
        {rnd.closed_how && <Badge variant="outline">{CLOSED_HOW_LABEL[rnd.closed_how] ?? rnd.closed_how}</Badge>}
      </div>
      {rnd.stage === 'waiting' && <p className="text-sm text-fg-muted">This checkpoint opens once the previous one is shared with the employee.</p>}
      {asEmployee && rnd.answers === null && rnd.stage !== 'waiting' && (
        <p className="text-sm text-fg-muted">Your supervisor is preparing this review. You will see it once it has been discussed with you.</p>
      )}
      {editing ? <Editor r={r} rnd={rnd} /> : rnd.answers && <ReadOnly form={r.form} rnd={rnd} />}
      {rnd.stage === 'ready_to_share' && r.can_assess && r.status === 'open' && <SharePanel r={r} rnd={rnd} />}
      {rnd.stage === 'acknowledgement' && asEmployee && rnd.ack_mode === 'system' && <AcknowledgePanel r={r} rnd={rnd} />}
      {rnd.stage === 'acknowledgement' && r.can_assess && rnd.ack_mode === 'paper' && <PaperPanel r={r} rnd={rnd} />}
      {rnd.stage === 'acknowledgement' && !asEmployee && rnd.ack_mode === 'system' && (
        <Alert tone="info" className="mt-4">Shared on {formatDateTime(rnd.shared_at!)}. Waiting for {r.employee_name} to acknowledge it in UniOps.</Alert>
      )}
      {rnd.stage === 'acknowledgement' && r.my_roles.includes('hr') && r.status === 'open' && <NotAcknowledged r={r} rnd={rnd} />}
      <AckRecord r={r} rnd={rnd} />
    </Card>
  )
}

function scaleOf(form: FormDefinition) {
  return [...form.scale].sort((a, b) => a.value - b.value)
}

function textRequired(form: FormDefinition, rnd: RoundDetail): boolean {
  return !!form.rounds?.find((x) => x.key === rnd.key)?.text_required
}

/** PR-WF-06: the reviewer's draft saves as they go; Submit checks what the form requires. */
function Editor({ r, rnd }: { r: ReviewDetail; rnd: RoundDetail }) {
  const form = r.form
  const [answers, setAnswers] = useState<Answers>(rnd.answers ?? {})
  const [missing, setMissing] = useState<string[]>(rnd.missing ?? [])
  const [state, setState] = useState<'saved' | 'saving' | 'dirty' | 'error'>('saved')
  const submit = useReviewAction()
  const first = useRef(true)
  const submitted = useRef(false)

  useEffect(() => {
    if (first.current) { first.current = false; return }
    if (submitted.current) return
    setState('dirty')
    const t = setTimeout(() => {
      setState('saving')
      perfApi.saveAnswers(r.id, rnd.seq, answers)
        .then((res) => { setMissing(res.missing); setState('saved') })
        // A save that arrives after Submit is refused (409: the stage moved on).
        // That is not an error for the person; the submitted answers stand.
        .catch((e: { status?: number }) => setState(submitted.current || e?.status === 409 ? 'saved' : 'error'))
    }, 700)
    return () => clearTimeout(t)
  }, [answers, r.id, rnd.seq])

  const set = (patch: Partial<Answers>) => setAnswers((a) => ({ ...a, ...patch }))
  const scale = scaleOf(form)
  const required = textRequired(form, rnd)

  return (
    <div className="space-y-5">
      {r.entered_by_hr && (
        <Alert tone="warning">The reviewer, {r.reviewer_name}, has no UniOps sign-in. Enter what they wrote on the paper form.</Alert>
      )}
      <ScaleLegend form={form} />
      {form.sections.map((s) => {
        if (s.type === 'competencies') return (
          <Section key={s.key} title={s.title}>
            <div className="divide-y divide-line rounded-lg border border-line">
              {s.items!.map((item) => (
                <div key={item.key} className="grid gap-3 p-3 md:grid-cols-[1fr_auto]">
                  <div>
                    <div className="text-sm font-medium text-fg">{item.name}</div>
                    <ul className="mt-1 list-disc pl-5 text-xs text-fg-muted">
                      {item.description.split('\n').map((line, i) => <li key={i}>{line}</li>)}
                    </ul>
                    {s.item_comment && (
                      <Textarea className="mt-2 w-full" rows={2} placeholder="Comments"
                        value={answers.item_comments?.[item.key] ?? ''}
                        onChange={(e) => set({ item_comments: { ...answers.item_comments, [item.key]: e.target.value } })} />
                    )}
                  </div>
                  <div className="flex flex-wrap items-start gap-3 md:flex-col md:gap-1.5" role="radiogroup" aria-label={item.name}>
                    {scale.map((lvl) => (
                      <Radio key={lvl.value} name={`${rnd.seq}-${item.key}`} label={`${lvl.value} – ${lvl.label}`}
                        checked={answers.ratings?.[item.key] === lvl.value}
                        onChange={() => set({ ratings: { ...answers.ratings, [item.key]: lvl.value } })} />
                    ))}
                  </div>
                </div>
              ))}
            </div>
          </Section>
        )
        if (s.type === 'comment') {
          const req = s.text_section ? required : !!s.required
          return (
            <FormField key={s.key} label={s.title} required={req} htmlFor={`r${rnd.seq}-${s.key}`}
              hint={s.text_section && !required ? `${s.prompt ?? ''} Optional at this checkpoint.` : s.prompt}>
              <Textarea id={`r${rnd.seq}-${s.key}`} className="w-full" rows={3} value={answers.comments?.[s.key] ?? ''}
                onChange={(e) => set({ comments: { ...answers.comments, [s.key]: e.target.value } })} />
            </FormField>
          )
        }
        if (s.type === 'overall' && s.mode === 'pick') return (
          <FormField key={s.key} label={s.title} required htmlFor={`r${rnd.seq}-overall`}>
            <Select id={`r${rnd.seq}-overall`} className="w-72" value={answers.overall ?? ''} onChange={(e) => set({ overall: e.target.value ? Number(e.target.value) : null })}>
              <option value="">Choose…</option>
              {scale.map((lvl) => <option key={lvl.value} value={lvl.value}>{lvl.value} – {lvl.label}</option>)}
            </Select>
          </FormField>
        )
        return null
      })}
      <div className="flex flex-wrap items-center gap-3 border-t border-line pt-4">
        <Button size="md" disabled={submit.isPending || state !== 'saved' || missing.length > 0}
          onClick={() => { submitted.current = true; submit.mutate(() => perfApi.submit(r.id, rnd.seq), { onError: () => { submitted.current = false } }) }}>
          {submit.isPending ? 'Submitting…' : 'Submit assessment'}
        </Button>
        <span className="text-xs text-fg-muted">
          {state === 'saving' ? 'Saving…' : state === 'dirty' ? 'Not saved yet' : state === 'error' ? 'Could not save — check your connection' : 'Draft saved'}
        </span>
      </div>
      {missing.length > 0 && <p className="text-xs text-fg-muted">Still needed: {missing.join('; ')}.</p>}
      {submit.error && <Alert tone="danger">{(submit.error as Error).message}</Alert>}
    </div>
  )
}

function ScaleLegend({ form }: { form: FormDefinition }) {
  return (
    <div className="rounded-lg bg-surface-subtle px-3 py-2 text-xs text-fg-secondary">
      <span className="font-medium">Scoring: </span>
      {scaleOf(form).map((lvl) => <span key={lvl.value} className="mr-3" title={lvl.description}>{lvl.value} – {lvl.label}</span>)}
    </div>
  )
}

function ReadOnly({ form, rnd }: { form: FormDefinition; rnd: RoundDetail }) {
  const a = rnd.answers ?? {}
  const label = (v: number | undefined | null) => {
    const lvl = form.scale.find((x) => x.value === v)
    return lvl ? `${lvl.value} – ${lvl.label}` : '—'
  }
  return (
    <div className="space-y-4">
      {form.sections.map((s) => {
        if (s.type === 'competencies') return (
          <Section key={s.key} title={s.title}>
            <div className="divide-y divide-line rounded-lg border border-line">
              {s.items!.map((item) => (
                <div key={item.key} className="flex flex-wrap items-start justify-between gap-2 p-3">
                  <div>
                    <div className="text-sm font-medium text-fg">{item.name}</div>
                    {a.item_comments?.[item.key] && <p className="mt-1 whitespace-pre-wrap text-sm text-fg-secondary">{a.item_comments[item.key]}</p>}
                  </div>
                  <Badge variant="outline">{label(a.ratings?.[item.key])}</Badge>
                </div>
              ))}
            </div>
          </Section>
        )
        if (s.type === 'comment') return (
          <div key={s.key}>
            <div className="text-xs font-medium text-fg-muted">{s.title}</div>
            <p className="mt-1 whitespace-pre-wrap text-sm text-fg">{a.comments?.[s.key] || '—'}</p>
          </div>
        )
        if (s.type === 'overall' && s.mode === 'pick') return (
          <div key={s.key} className="text-sm"><span className="font-medium text-fg">{s.title}: </span>{label(a.overall)}</div>
        )
        return null
      })}
    </div>
  )
}

/** PR-RES-07: the meeting is held, then Share (in the system) or Print for signature. */
function SharePanel({ r, rnd }: { r: ReviewDetail; rnd: RoundDetail }) {
  const action = useReviewAction()
  const [meeting, setMeeting] = useState(todayISO())
  return (
    <div className="mt-5 rounded-lg border border-line bg-surface-subtle p-4">
      <h3 className="text-sm font-semibold text-fg">Discuss the review with {r.employee_name}</h3>
      <p className="mt-1 text-xs text-fg-muted">
        After the meeting, share it in UniOps for the employee to acknowledge, or print it for signature when they have no UniOps sign-in.
      </p>
      <div className="mt-3 flex flex-wrap items-end gap-3">
        <FormField label="Meeting date" required>
          <Input type="date" value={meeting} onChange={(e) => setMeeting(e.target.value)} />
        </FormField>
        <Button size="md" disabled={!meeting || action.isPending}
          onClick={() => action.mutate(() => perfApi.share(r.id, rnd.seq, meeting, 'system'))}>Share in UniOps</Button>
        <Button variant="secondary" size="md" disabled={!meeting || action.isPending}
          onClick={() => action.mutate(async () => { await perfApi.share(r.id, rnd.seq, meeting, 'paper'); await perfApi.pdf(r.id) })}>
          <Printer className="h-4 w-4" />Print for signature
        </Button>
      </div>
      {action.error && <Alert tone="danger" className="mt-3">{(action.error as Error).message}</Alert>}
    </div>
  )
}

/** PR-RES-08: the employee acknowledges; disagreement needs a comment. */
function AcknowledgePanel({ r, rnd }: { r: ReviewDetail; rnd: RoundDetail }) {
  const action = useReviewAction()
  const [comments, setComments] = useState('')
  const [disagree, setDisagree] = useState(false)
  return (
    <div className="mt-5 rounded-lg border border-line bg-surface-subtle p-4">
      <h3 className="text-sm font-semibold text-fg">Acknowledge your review</h3>
      <p className="mt-1 text-xs text-fg-muted">{r.form.acknowledgement}</p>
      <FormField label="Your comments" className="mt-3" hint={disagree ? 'Required when you disagree.' : 'Optional.'}>
        <Textarea className="w-full" rows={3} value={comments} onChange={(e) => setComments(e.target.value)} />
      </FormField>
      <Checkbox className="mt-2" label="I disagree with this review" checked={disagree} onChange={(e) => setDisagree(e.target.checked)} />
      <Button className="mt-3" size="md" disabled={action.isPending || (disagree && !comments.trim())}
        onClick={() => action.mutate(() => perfApi.acknowledge(r.id, rnd.seq, comments, disagree))}>
        {action.isPending ? 'Saving…' : 'Acknowledge'}
      </Button>
      {action.error && <Alert tone="danger" className="mt-3">{(action.error as Error).message}</Alert>}
    </div>
  )
}

/** PR-PAP-03 / 04: upload the signed copy, or record that the employee refused to sign. */
function PaperPanel({ r, rnd }: { r: ReviewDetail; rnd: RoundDetail }) {
  const action = useReviewAction()
  const [files, setFiles] = useState<File[]>([])
  const [signedOn, setSignedOn] = useState(todayISO())
  const [comments, setComments] = useState('')
  const [disagree, setDisagree] = useState(false)
  const [refused, setRefused] = useState(false)
  const [witness, setWitness] = useState('')
  const sendIt = () => {
    const fd = new FormData()
    if (refused) {
      fd.set('refused', 'true')
      if (witness.trim()) fd.set('witness', witness.trim())
    } else {
      files.forEach((f) => fd.append('files', f))
      fd.set('signed_on', signedOn)
      if (comments.trim()) fd.set('comments', comments.trim())
      fd.set('disagree', String(disagree))
    }
    action.mutate(() => perfApi.paper(r.id, rnd.seq, fd))
  }
  return (
    <div className="mt-5 rounded-lg border border-line bg-surface-subtle p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-semibold text-fg">Signed copy</h3>
        <Button variant="link" className="text-sm" onClick={() => action.mutate(() => perfApi.pdf(r.id))}><Printer className="h-4 w-4" />Print again</Button>
      </div>
      <Checkbox className="mt-2" label="The employee refused to sign" checked={refused} onChange={(e) => setRefused(e.target.checked)} />
      {refused ? (
        <FormField label="Witness (optional)" className="mt-3">
          <Input className="w-80" value={witness} onChange={(e) => setWitness(e.target.value)} />
        </FormField>
      ) : (
        <div className="mt-3 space-y-3">
          <FormField label="Signed scan or photos" required hint="PDF or photos, several pages allowed, up to 15 MB each.">
            <FileInput multiple accept="application/pdf,image/png,image/jpeg,image/heic,image/webp"
              onChange={(e) => setFiles(Array.from(e.target.files ?? []))} />
          </FormField>
          <FormField label="Date signed" required><Input type="date" value={signedOn} onChange={(e) => setSignedOn(e.target.value)} /></FormField>
          <FormField label="Employee comments written on the form" hint="Optional: type them in; the scan stays the original.">
            <Textarea className="w-full" rows={2} value={comments} onChange={(e) => setComments(e.target.value)} />
          </FormField>
          <Checkbox label="The employee marked that they disagree" checked={disagree} onChange={(e) => setDisagree(e.target.checked)} />
        </div>
      )}
      <Button className="mt-3" size="md" disabled={action.isPending || (!refused && (files.length === 0 || !signedOn))} onClick={sendIt}>
        {action.isPending ? 'Saving…' : refused ? 'Record refusal' : 'Upload signed copy'}
      </Button>
      {action.error && <Alert tone="danger" className="mt-3">{(action.error as Error).message}</Alert>}
    </div>
  )
}

function AckRecord({ r, rnd }: { r: ReviewDetail; rnd: RoundDetail }) {
  const action = useReviewAction()
  const files = r.files.filter((f) => f.round_seq === rnd.seq)
  if (rnd.stage !== 'closed') return null
  return (
    <div className="mt-5 space-y-2 border-t border-line pt-4 text-sm">
      {rnd.meeting_date && <p className="text-fg-muted">Discussed on {formatDate(rnd.meeting_date)}.</p>}
      {rnd.closed_how === 'acknowledged' && rnd.acknowledged_at && <p>Acknowledged in UniOps on {formatDateTime(rnd.acknowledged_at)}.</p>}
      {rnd.closed_how === 'paper' && <p>Signed on paper on {rnd.signed_on ? formatDate(rnd.signed_on) : '—'}.</p>}
      {rnd.closed_how === 'refused' && <p>The employee refused to sign{rnd.witness ? ` (witness: ${rnd.witness})` : ''}.</p>}
      {rnd.disagree && <Badge variant="warning">Employee disagrees</Badge>}
      {rnd.employee_comments && (
        <div><div className="text-xs font-medium text-fg-muted">Employee comments</div>
          <p className="mt-1 whitespace-pre-wrap">{rnd.employee_comments}</p></div>
      )}
      {files.length > 0 && (
        <div className="flex flex-wrap gap-2">
          {files.map((f) => (
            <Button key={f.id} variant="secondary" size="sm" disabled={action.isPending}
              onClick={() => action.mutate(() => perfApi.file(r.id, f.id))}><FileText className="h-3.5 w-3.5" />{f.file_name}</Button>
          ))}
        </div>
      )}
    </div>
  )
}

/** PR-RES-09: HR closes a checkpoint the employee did not acknowledge. */
function NotAcknowledged({ r, rnd }: { r: ReviewDetail; rnd: RoundDetail }) {
  const [open, setOpen] = useState(false)
  const [note, setNote] = useState('')
  const qc = useQueryClient()
  const after = rnd.not_acknowledged_after
  if (after && todayISO() <= after) {
    return <p className="mt-3 text-xs text-fg-muted">Can be closed as not acknowledged after {formatDate(after)} (due date plus the grace period).</p>
  }
  return (
    <div className="mt-3">
      <Button variant="link" className="text-sm" onClick={() => setOpen(true)}>Close as not acknowledged…</Button>
      {open && (
        <ConfirmDialog title="Close as not acknowledged" confirmLabel="Close it" onClose={() => setOpen(false)}
          message={`For when ${r.employee_name} does not acknowledge the review, e.g. refuses to sign. The note is kept on the record.`}
          confirmDisabled={!note.trim()}
          onConfirm={async () => { await cycleApi.notAcknowledged(r.id, rnd.seq, note); setOpen(false); qc.invalidateQueries({ queryKey: ['perf'] }) }}>
          <FormField label="What happened" required><Textarea className="w-full" rows={2} value={note} onChange={(e) => setNote(e.target.value)} /></FormField>
        </ConfirmDialog>
      )}
    </div>
  )
}

function SemiAnnual({ r }: { r: ReviewDetail }) {
  const s = r.semi_annual!
  const rnd = s.rounds[0]
  return (
    <Card className="mb-4 p-4">
      <div className="mb-3 flex items-center gap-2">
        <h2 className="text-base font-semibold text-fg">Semi-annual review of this year</h2>
        <span className="font-mono text-xs text-fg-muted">{s.number}</span>
        {rnd && <StageBadge stage={rnd.stage} />}
      </div>
      {rnd?.answers ? <ReadOnly form={s.form} rnd={rnd} /> : <p className="text-sm text-fg-muted">Not shared yet.</p>}
    </Card>
  )
}

// ── Outcome (PR-PRB-06) ──────────────────────────────────────────────────────

/** The ISO day after an ISO date. Pure date arithmetic in UTC, so the
 *  browser's time zone can never shift it. */
function nextDay(iso: string): string {
  const [y, m, d] = iso.split('-').map(Number)
  return new Date(Date.UTC(y, m - 1, d + 1)).toISOString().slice(0, 10)
}

function OutcomePanel({ r }: { r: ReviewDetail }) {
  const action = useReviewAction()
  const [outcome, setOutcome] = useState('confirm')
  const [note, setNote] = useState('')
  const [extendedTo, setExtendedTo] = useState('')
  // The new end date must be after the last checkpoint's (16-week) date.
  const lastDue = r.rounds[r.rounds.length - 1]?.due_date ?? r.start_date
  const firstAllowed = nextDay(lastDue)
  const allClosed = r.rounds.every((x) => x.stage === 'closed')
  if (r.status === 'awaiting_hr') {
    return (
      <Card className="mt-4 p-4">
        <h2 className="text-base font-semibold text-fg">Outcome waiting for HR</h2>
        <p className="mt-1 text-sm">{OUTCOME_LABEL[r.outcome!]}{r.extended_to ? ` to ${formatDate(r.extended_to)}` : ''}: {r.outcome_note}</p>
        {r.my_roles.includes('hr') && (
          <div className="mt-3 space-y-2">
            <FormField label="Note" hint="Required to return it."><Textarea className="w-full" rows={2} value={note} onChange={(e) => setNote(e.target.value)} /></FormField>
            <div className="flex gap-2">
              <Button size="md" disabled={action.isPending} onClick={() => action.mutate(() => perfApi.decide(r.id, true, note))}>Approve</Button>
              <Button variant="secondary" size="md" disabled={action.isPending || !note.trim()}
                onClick={() => action.mutate(() => perfApi.decide(r.id, false, note))}>Return to the reviewer</Button>
            </div>
          </div>
        )}
        {action.error && <Alert tone="danger" className="mt-3">{(action.error as Error).message}</Alert>}
      </Card>
    )
  }
  if (r.status !== 'open' || !allClosed || !r.can_assess) return null
  return (
    <Card className="mt-4 p-4">
      <h2 className="text-base font-semibold text-fg">Probation outcome</h2>
      <p className="mt-1 text-xs text-fg-muted">Confirm closes the review. Extend and Do not confirm go to HR for approval.</p>
      <div className="mt-3 flex flex-wrap items-end gap-3">
        <FormField label="Outcome" required>
          <Select value={outcome} onChange={(e) => setOutcome(e.target.value)}>
            <option value="confirm">Confirm</option>
            <option value="extend">Extend</option>
            <option value="not_confirmed">Do not confirm</option>
          </Select>
        </FormField>
        {outcome === 'extend' && (
          <FormField label="Extend to" required hint={`After ${formatDate(lastDue)}`}>
            <Input type="date" min={firstAllowed} value={extendedTo} onChange={(e) => setExtendedTo(e.target.value)} />
          </FormField>
        )}
      </div>
      <FormField label="Reason" required={outcome !== 'confirm'} className="mt-3">
        <Textarea className="w-full" rows={2} value={note} onChange={(e) => setNote(e.target.value)} />
      </FormField>
      <Button className="mt-3" size="md"
        disabled={action.isPending || (outcome !== 'confirm' && !note.trim()) || (outcome === 'extend' && !(extendedTo > lastDue))}
        onClick={() => action.mutate(() => perfApi.outcome(r.id, outcome, note, outcome === 'extend' ? extendedTo : null))}>
        Record outcome
      </Button>
      {action.error && <Alert tone="danger" className="mt-3">{(action.error as Error).message}</Alert>}
    </Card>
  )
}

// ── Notes and activity ───────────────────────────────────────────────────────

function Notes({ r }: { r: ReviewDetail }) {
  const action = useReviewAction()
  const [body, setBody] = useState('')
  const [shared, setShared] = useState(false)
  const canWrite = r.my_roles.includes('reviewer') || r.my_roles.includes('hr')
  return (
    <Section title="Progress notes" description={canWrite ? 'Private notes are seen by the reviewer, the department manager and HR only.' : undefined}>
      {canWrite && r.status === 'open' && (
        <div className="space-y-2">
          <Textarea className="w-full" rows={2} placeholder="Something worth remembering for the review…" value={body} onChange={(e) => setBody(e.target.value)} />
          <div className="flex items-center gap-3">
            <Checkbox label="Share with the employee" checked={shared} onChange={(e) => setShared(e.target.checked)} />
            <Button size="sm" disabled={!body.trim() || action.isPending}
              onClick={() => action.mutate(() => perfApi.note(r.id, body, shared), { onSuccess: () => { setBody(''); setShared(false) } })}>Add note</Button>
          </div>
          {action.error && <Alert tone="danger">{(action.error as Error).message}</Alert>}
        </div>
      )}
      {r.notes.length === 0 ? <p className="text-sm text-fg-muted">No notes.</p> : (
        <ul className="space-y-2">
          {r.notes.map((n) => (
            <li key={n.id} className="rounded-lg border border-line p-3 text-sm">
              <div className="mb-1 flex items-center gap-2 text-xs text-fg-muted">
                <span>{n.author} · {formatDateTime(n.created_at)}</span>
                {!n.shared && <Badge variant="outline" size="sm">Private</Badge>}
              </div>
              <p className="whitespace-pre-wrap">{n.body}</p>
            </li>
          ))}
        </ul>
      )}
    </Section>
  )
}

function Activity({ r }: { r: ReviewDetail }) {
  const rounds = useMemo(() => Object.fromEntries(r.rounds.map((x) => [x.seq, x.label])), [r.rounds])
  return (
    <Section title="Activity">
      <ul className="max-h-96 space-y-1.5 overflow-auto text-sm">
        {r.events.map((e, i) => (
          <li key={i} className="flex gap-2">
            <span className="shrink-0 text-xs text-fg-muted">{formatDateTime(e.at)}</span>
            <span>{EVENT_LABEL[e.action] ?? e.action}{e.round_seq && r.rounds.length > 1 ? ` (${rounds[e.round_seq]})` : ''} · {e.actor ?? 'System'}</span>
          </li>
        ))}
      </ul>
    </Section>
  )
}

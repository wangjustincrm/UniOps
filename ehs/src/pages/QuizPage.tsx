/**
 * Training quizzes: building one, and taking one on a phone.
 *
 * Two audiences in one file because they are two views of the same object and
 * splitting them would mean keeping two route trees in step. What is *not*
 * shared is the data: the taking view fetches `/questions`, which carries no
 * answers, and the authoring view fetches `/answer-key`, which does. Neither
 * component can accidentally render the other's payload, because they are
 * different requests with different shapes.
 *
 * The taking view is the one that matters. It is used standing up, on a phone,
 * at the end of a session — so one question per screen, big targets, and the
 * result explains every wrong answer rather than just scoring it. A quiz that
 * only tells you that you failed is a filter, not training.
 */
import { useState, useEffect, useRef } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom'
import { deriveTabMeta, useOptionalTabStoreApi } from '@uniops/shell'
import { ehsRoutes } from '@/app/routes'
import { Check, ClipboardList, Plus, QrCode, Trash2, UserCheck, X } from 'lucide-react'
import { api, ApiError } from '@/lib/api'
import { Pagination, SearchBox, useListView } from '@/components/ListView'
import { formatDate } from '@/lib/formatDate'
import QrPanel from '@/components/QrPanel'
import { usePermissions } from '@/hooks/usePermissions'
import {
  Card, Empty, ErrorNote, Field, inputClass, PageHeader, primaryButton, secondaryButton, SectionTitle, LoadFailedNote,
} from '@/components/ui'

interface Quiz {
  id: string; course_id: string | null; document_id: string | null; title: string; intro: string | null
  pass_mark_percent: number; max_attempts: number | null
  is_active: boolean; qr_token: string | null; question_count: number; marked_count: number
  /** How many times it has been answered, by anybody. */
  attempt_count: number
}
interface LearnerQuestion {
  id: string; seq: number; prompt: string; kind: string
  options: { key: string; label: string }[]; points: number
}
interface AuthorQuestion extends LearnerQuestion {
  correct: string[]; explanation: string | null
}
interface Marked {
  question_id: string; prompt: string; correct: boolean
  your_answer: string[]; right_answer: string[]; explanation: string | null
}
interface Attempt {
  id: string; score_percent: string; points_scored: number; points_possible: number
  passed: boolean; pass_mark_percent: number; submitted_at: string
  training_record_id: string | null; marked: Marked[]
  /** The session this attempt counted toward, if it was taken at one. */
  delivery_id: string | null
}
interface Results {
  people: number; passed: number; pass_rate: number | null
  average_score: number | null; total_attempts: number
  by_question: { question_id: string; prompt: string; got_it_wrong: number; of: number }[]
  feedback?: FeedbackStat[]
}
interface FeedbackStat {
  question_id: string; prompt: string; kind: string; answered: number; of: number
  counts: { key: string; label: string; count: number }[]; average: number | null; comments: string[]
}

/**
 * ★ UAT 15: "a training course feedback form … add these questions to the
 * quiz" — a 1–4 star rating, Excellent / Good / Average / Poor / N/A with no
 * right answer, and a comment box. Asked, never marked, and they may be
 * skipped; their choices are the server's, the same on every quiz.
 */
const FEEDBACK_KINDS = ['rating', 'likert', 'comment']
const isFeedback = (kind: string) => FEEDBACK_KINDS.includes(kind)
interface Course { id: string; code: string; name: string }

// ── List ─────────────────────────────────────────────────────────────────────

export default function QuizPage() {
  const navigate = useNavigate()
  const { can } = usePermissions()
  const mayWrite = can('ehs.training.write')
  // ★ UAT 22: the results are read with the training register's permission.
  const mayReadResults = can('ehs.training.read')
  const [creating, setCreating] = useState(false)
  // ★ UAT 14: "Create a way to copy quizzes and rename them."
  const [copying, setCopying] = useState<Quiz | null>(null)
  const [renaming, setRenaming] = useState<{ id: string; title: string } | null>(null)
  const queryClient = useQueryClient()
  const rename = useMutation({
    mutationFn: (r: { id: string; title: string }) =>
      api.patch<Quiz>(`/api/v1/quizzes/${r.id}`, { title: r.title.trim() }),
    onSuccess: () => { setRenaming(null); queryClient.invalidateQueries({ queryKey: ['quizzes'] }) },
  })
  // ★ Round-6 review: a quiz could not be taken out of use, so one put on a
  // document by mistake held its signing. Pressed twice, because it stops the
  // document or course asking for it.
  const [retiring, setRetiring] = useState<string | null>(null)
  const retire = useMutation({
    mutationFn: (id: string) => api.post(`/api/v1/quizzes/${id}/retire`),
    onSuccess: () => { setRetiring(null); queryClient.invalidateQueries({ queryKey: ['quizzes'] }) },
  })

  const quizzes = useQuery({
    queryKey: ['quizzes'],
    queryFn: () => api.get<Quiz[]>('/api/v1/quizzes'),
  })
  const list = useListView(quizzes.data, (q) => [q.title, q.intro])

  return (
    <div className="p-4">
      <PageHeader title="Quizzes"
                  subtitle="Answered on a phone at the end of a session. A pass writes the training record.">
        {mayWrite && (
          <button type="button" className={primaryButton} onClick={() => setCreating(true)}>
            <Plus className="h-4 w-4" aria-hidden />
            New quiz
          </button>
        )}
      </PageHeader>

      {creating && <NewQuizForm onClose={() => setCreating(false)} />}
      {copying && <NewQuizForm key={copying.id} copyOf={copying} onClose={() => setCopying(null)} />}


      <SearchBox value={list.query} onChange={list.setQuery}

                 placeholder="Search by title" />


      {quizzes.data?.length === 0 && !creating ? (
        <Empty>
          None yet. A quiz is attached to a course, and passing it puts a record
          in the person&rsquo;s file — the same record a classroom session would.
        </Empty>
      ) : (
        <ul className="flex flex-col gap-2">
          {list.pageRows.map((q) => (
            <li key={q.id}>
              <Card>
                <div className="flex flex-wrap items-start gap-3">
                  <ClipboardList className="mt-0.5 h-5 w-5 shrink-0 text-primary-600" aria-hidden />
                  <span className="min-w-0 flex-1">
                    {renaming?.id === q.id ? (
                      <span className="flex flex-wrap items-center gap-2">
                        <input className={`${inputClass} min-w-0 flex-1`} value={renaming.title} autoFocus
                               aria-label="New title" maxLength={200}
                               onChange={(e) => setRenaming({ id: q.id, title: e.target.value })}
                               onKeyDown={(e) => {
                                 if (e.key === 'Enter' && renaming.title.trim() && !rename.isPending) rename.mutate(renaming)
                                 if (e.key === 'Escape') setRenaming(null)
                               }} />
                        <button type="button" className={primaryButton}
                                disabled={!renaming.title.trim() || rename.isPending}
                                onClick={() => { if (renaming.title.trim() && !rename.isPending) rename.mutate(renaming) }}>
                          {rename.isPending ? 'Saving…' : 'Save'}
                        </button>
                        <button type="button" className={secondaryButton} onClick={() => setRenaming(null)}>Cancel</button>
                      </span>
                    ) : (
                      <span className="block text-sm font-semibold text-neutral-900">{q.title}</span>
                    )}
                    {renaming?.id === q.id && <ErrorNote error={rename.error} />}
                    <span className="mt-0.5 block text-xs text-neutral-500">
                      {q.question_count} question{q.question_count === 1 ? '' : 's'} ·
                      {q.question_count > 0 && q.marked_count === 0
                        ? 'feedback only, not marked' : `pass at ${q.pass_mark_percent}%`}
                      {q.max_attempts && ` · ${q.max_attempts} attempts`}
                    </span>
                  </span>
                  <span className="flex min-w-0 shrink-0 flex-wrap gap-2">
                    <button type="button" className={secondaryButton}
                            onClick={() => navigate(`/quizzes/${q.id}/take`)}>
                      Take it
                    </button>
                    {mayWrite && (
                      <button type="button" className={secondaryButton}
                              onClick={() => navigate(`/quizzes/${q.id}/edit`)}>
                        Edit
                      </button>
                    )}
                    {/* ★ UAT 22: "once a course quiz has been completed on the
                        list of quizzes add an additional button titled results
                        … similar to the way results are displayed now when the
                        edit button on completed quizzes is pressed." */}
                    {mayReadResults && q.attempt_count > 0 && (
                      <button type="button" className={secondaryButton}
                              onClick={() => navigate(`/quizzes/${q.id}/results`)}>
                        Results
                      </button>
                    )}
                    {mayWrite && renaming?.id !== q.id && (
                      <button type="button" className={secondaryButton}
                              onClick={() => { rename.reset(); setRenaming({ id: q.id, title: q.title }) }}>
                        Rename
                      </button>
                    )}
                    {mayWrite && (
                      <button type="button" className={secondaryButton}
                              onClick={() => { setCreating(false); setCopying(q); window.scrollTo({ top: 0 }) }}>
                        Copy
                      </button>
                    )}
                    {mayWrite && (
                      <button type="button" className={secondaryButton}
                              disabled={retire.isPending}
                              onClick={() => {
                                if (retire.isPending) return
                                if (retiring === q.id) retire.mutate(q.id)
                                else setRetiring(q.id)
                              }}>
                        {retiring === q.id ? (retire.isPending ? 'Retiring…' : 'Confirm: retire') : 'Retire'}
                      </button>
                    )}
                  </span>
                  {retiring === q.id && (
                    <p className="w-full text-xs text-neutral-600">
                      Retiring takes it out of use: its document or course stops asking for it.
                      Past attempts are kept.
                      <button type="button" className="ml-2 font-medium text-primary-700"
                              onClick={() => setRetiring(null)}>Keep it</button>
                    </p>
                  )}
                  {retiring === q.id && <div className="w-full"><ErrorNote error={retire.error} /></div>}
                </div>
              </Card>
            </li>
          ))}
        </ul>
      )}

      <Pagination page={list.page} pageCount={list.pageCount} total={list.total}
                  onPage={list.setPage} noun="quizzes" />
    </div>
  )
}

/**
 * A new quiz, or — ★ UAT 14 — a copy of one: its questions, answers, intro,
 * pass mark and attempts, under a new title and for whichever course or
 * document it is to test. The original and its attempts are untouched, which
 * is also how a quiz somebody has already taken gets new questions.
 */
function NewQuizForm({ onClose, copyOf }: { onClose: () => void; copyOf?: Quiz }) {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [title, setTitle] = useState(copyOf ? `Copy of ${copyOf.title}`.slice(0, 200) : '')
  // ★ Review R13: a copy starts on no course or document. On the original's
  // it would at once become the quiz that course or document asks for —
  // before its questions were changed.
  const [courseId, setCourseId] = useState('')
  const [documentId, setDocumentId] = useState('')
  // Round 6: a quiz tests a course or a document, not both.
  const [tests, setTests] = useState<'course' | 'document'>('course')
  const [passMark, setPassMark] = useState(String(copyOf?.pass_mark_percent ?? 80))

  const courses = useQuery({
    queryKey: ['courses'],
    queryFn: () => api.get<Course[]>('/api/v1/training/courses'),
  })
  const documents = useQuery({
    queryKey: ['documents', 'published'],
    queryFn: () => api.get<{ id: string; doc_no: string; title: string; version: string }[]>(
      '/api/v1/documents?status=published'),
    enabled: tests === 'document',
  })

  const create = useMutation({
    mutationFn: () => api.post<Quiz>(copyOf ? `/api/v1/quizzes/${copyOf.id}/copy` : '/api/v1/quizzes', {
      title: title.trim(), pass_mark_percent: Number(passMark),
      course_id: tests === 'course' ? (courseId || null) : null,
      document_id: tests === 'document' ? (documentId || null) : null,
    }),
    onSuccess: (q) => {
      queryClient.invalidateQueries({ queryKey: ['quizzes'] })
      onClose()
      navigate(`/quizzes/${q.id}/edit`)
    },
  })

  return (
    <Card className="mb-4">
      <div className="mb-3 flex items-center justify-between">
        <h2 className="text-sm font-semibold text-neutral-900">
          {copyOf ? `Copy “${copyOf.title}”` : 'New quiz'}
        </h2>
        <button type="button" onClick={onClose} aria-label="Close"
                className="rounded p-1 text-neutral-400 hover:bg-neutral-50">
          <X className="h-4 w-4" />
        </button>
      </div>
      <div className="grid gap-3 sm:grid-cols-3">
        <div className="sm:col-span-2">
          <Field label="Title">
            <input className={inputClass} value={title}
                   onChange={(e) => setTitle(e.target.value)}
                   placeholder="WHMIS 2015 — end of session check" />
          </Field>
        </div>
        <Field label="Pass mark %">
          <input className={inputClass} inputMode="numeric" value={passMark}
                 onChange={(e) => setPassMark(e.target.value.replace(/[^0-9]/g, ''))} />
        </Field>
        <div className="sm:col-span-3 flex flex-wrap gap-4 text-sm text-neutral-800">
          <label className="flex items-center gap-2">
            <input type="radio" name="tests" checked={tests === 'course'}
                   onChange={() => setTests('course')} />
            {/* ★ UAT 21: "change the name from 'it tests a training course' to
                'Put a Quiz on a Training Course'" and the document one alike. */}
            Put a Quiz on a Training Course
          </label>
          <label className="flex items-center gap-2">
            <input type="radio" name="tests" checked={tests === 'document'}
                   onChange={() => setTests('document')} />
            Put a Quiz on a Document
          </label>
        </div>
        {tests === 'course' ? (
          <div className="sm:col-span-3">
            {/* ★ Round 6: a pass marks the session roster; the person running
                the session marks the pass and closing it issues the record. */}
            <Field label="Course"
                   hint="Sessions of this course show its code. A pass is marked on the roster; the person running the session confirms it. Leave blank for practice only.">
              <select className={inputClass} value={courseId}
                      onChange={(e) => setCourseId(e.target.value)}>
                <option value="">No course — practice only</option>
                {courses.data?.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
              </select>
            </Field>
          </div>
        ) : (
          <div className="sm:col-span-3">
            {/* ★ Round 6: "add a quiz to a document". */}
            <Field label="Document"
                   hint="Anyone asked to sign it passes this first. It moves to each new version.">
              <select className={inputClass} value={documentId}
                      onChange={(e) => setDocumentId(e.target.value)}>
                <option value="">Choose a published document</option>
                {documents.data?.map((d) => (
                  <option key={d.id} value={d.id}>{d.doc_no} · {d.title} (v{d.version})</option>
                ))}
              </select>
            </Field>
          </div>
        )}
      </div>
      {copyOf && (
        <p className="mt-2 text-xs text-neutral-500">
          The copy starts as practice only. Change its questions first; giving it a course or
          document makes it the quiz that course or document asks for, in place of the one there now.
        </p>
      )}
      <ErrorNote error={create.error} />
      <div className="mt-3 flex justify-end gap-2">
        <button type="button" className={secondaryButton} onClick={onClose}>Cancel</button>
        <button type="button" className={primaryButton}
                disabled={!title.trim() || create.isPending || (tests === 'document' && !documentId)}
                onClick={() => { if (!create.isPending) create.mutate() }}>
          {create.isPending ? (copyOf ? 'Copying…' : 'Creating…')
            : copyOf ? `Copy it with its ${copyOf.question_count} question${copyOf.question_count === 1 ? '' : 's'}`
            : 'Create and add questions'}
        </button>
      </div>
    </Card>
  )
}

// ── Taking ───────────────────────────────────────────────────────────────────

/**
 * One question per screen. Used standing up, on a phone, so the targets are
 * large and there is nothing else on the page.
 */
export function TakeQuizPage() {
  const { id = '' } = useParams()
  const takeNavigate = useNavigate()
  const takeLocation = useLocation()
  const tabs = useOptionalTabStoreApi()
  const [index, setIndex] = useState(0)
  const [answers, setAnswers] = useState<Record<string, string[]>>({})
  const [result, setResult] = useState<Attempt | null>(null)

  const quiz = useQuery({
    queryKey: ['quiz', id],
    queryFn: () => api.get<Quiz>(`/api/v1/quizzes/${id}`),
  })
  // Deliberately the learner endpoint. It carries no answers.
  const questions = useQuery({
    queryKey: ['quiz-questions', id],
    queryFn: () => api.get<LearnerQuestion[]>(`/api/v1/quizzes/${id}/questions`),
  })

  // ★ Round 5, box 4: scanning the code in the room puts you on that
  // session's roster. Done as the page opens rather than on passing, because
  // what HSE is short of is attendance — failing the quiz does not mean you
  // were not there. It never stands between anybody and the quiz: a failed or
  // empty join leaves the quiz exactly as it was.
  const [joined, setJoined] = useState<JoinOut | null>(null)
  const join = useMutation({
    mutationFn: (deliveryId?: string) => api.post<JoinOut>(
      `/api/v1/quizzes/${id}/join`, { delivery_id: deliveryId ?? null }),
    onSuccess: setJoined,
  })
  const asked = useRef(false)
  useEffect(() => {
    if (asked.current || !id) return
    asked.current = true
    join.mutate(undefined)
  }, [id, join])

  const takeClient = useQueryClient()
  const submit = useMutation({
    mutationFn: () => api.post<Attempt>(`/api/v1/quizzes/${id}/attempts`, {
      answers, delivery_id: joined?.joined?.id ?? null,
    }),
    onSuccess: (r) => {
      setResult(r)
      // ★ A document's page is kept alive in its tab; without this it would
      // still say "pass the quiz first" when the person goes back to sign.
      const docId = quiz.data?.document_id
      if (docId) takeClient.invalidateQueries({ queryKey: ['document', docId] })
      // ★ Round 8 (open box): "when a worker opens and completes the quiz, close
      // the quiz window when the worker clicks on the quiz finish button. return
      // to the document screen so the worker just needs to sign the document."
      // Only on a pass: a fail stays here, with what was wrong and a retake.
      if (docId && r.passed) {
        // The tab's key is derived from the route, not the path.
        const here = deriveTabMeta(ehsRoutes, takeLocation.pathname)?.key
        takeNavigate(`/documents/${docId}`)
        if (here) setTimeout(() => tabs?.getState().closeTab(here), 0)
      }
    },
  })

  if (questions.isLoading) return <p className="p-4 text-sm text-neutral-500">Loading…</p>
  // ★ "This quiz has no questions yet" is a claim about the quiz. Nothing worse
  // follows from getting it wrong — the early return means no empty attempt can
  // be submitted and recorded as training — but it sends somebody to ask HSE
  // why a quiz they were told to take is empty.
  if (questions.isError) {
    // A retired quiz is refused with its own message, which says what to do.
    if (questions.error instanceof ApiError && questions.error.status === 409) {
      return <div className="p-4"><Empty>{questions.error.message}</Empty></div>
    }
    return <div className="p-4"><LoadFailedNote what="This quiz" /></div>
  }
  const rows = questions.data ?? []
  if (rows.length === 0) {
    return <div className="p-4"><Empty>This quiz has no questions yet.</Empty></div>
  }

  if (result) {
    return (
      <>
        <div className="mx-auto max-w-xl px-4 pt-4"><RosterNote join={join} got={joined} /></div>
        <ResultView attempt={result} quizId={id} documentId={quiz.data?.document_id ?? null} />
      </>
    )
  }

  const q = rows[index]
  const chosen = answers[q.id] ?? []
  const multi = q.kind === 'multi'
  const feedback = isFeedback(q.kind)
  const last = index === rows.length - 1
  // Feedback may be skipped; every marked question needs an answer.
  const answeredAll = rows.every((r) => isFeedback(r.kind) || (answers[r.id] ?? []).length > 0)
  const setText = (text: string) =>
    setAnswers((a) => {
      const next = { ...a }
      if (text.trim()) next[q.id] = [text]
      else delete next[q.id]
      return next
    })

  const toggle = (key: string) => {
    setAnswers((a) => {
      const current = a[q.id] ?? []
      if (multi) {
        return { ...a, [q.id]: current.includes(key)
          ? current.filter((k) => k !== key) : [...current, key] }
      }
      return { ...a, [q.id]: [key] }
    })
  }

  return (
    <div className="mx-auto max-w-xl p-4">
      <p className="text-sm font-semibold uppercase tracking-wider text-neutral-500">
        {quiz.data?.title}
      </p>
      <RosterNote join={join} got={joined}
                  onPick={(deliveryId) => { if (!join.isPending) join.mutate(deliveryId) }} />
      <div className="mt-2 mb-4 flex items-center gap-2">
        <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-neutral-200">
          <div className="h-full rounded-full bg-primary-500 transition-all"
               style={{ width: `${((index + 1) / rows.length) * 100}%` }} aria-hidden />
        </div>
        <span className="shrink-0 text-sm tabular-nums text-neutral-500">
          {index + 1} / {rows.length}
        </span>
      </div>

      <h1 className="mb-1 text-xl font-semibold leading-snug text-neutral-900">
        {q.prompt}
      </h1>
      {multi && (
        <p className="mb-3 text-sm text-neutral-500">
          Pick every one that applies — a partly right answer scores nothing here.
        </p>
      )}
      {feedback && (
        <p className="mb-3 text-sm text-neutral-500">
          Your opinion of the training — there is no right answer, and you may skip it.
        </p>
      )}

      {q.kind === 'comment' ? (
        <textarea rows={5} value={chosen[0] ?? ''} maxLength={2000} aria-label={q.prompt}
                  onChange={(e) => setText(e.target.value)}
                  className="mt-3 w-full rounded-xl border border-neutral-300 px-4 py-3 text-base focus:border-primary-400 focus:outline-none" />
      ) : q.kind === 'rating' ? (
        <div className="mt-3 grid grid-cols-4 gap-2" role="radiogroup" aria-label={q.prompt}>
          {q.options.map((o) => {
            const stars = Number(o.key)
            const lit = chosen.length > 0 && Number(chosen[0]) >= stars
            return (
              <button key={o.key} type="button" role="radio" aria-checked={chosen[0] === o.key}
                      onClick={() => toggle(o.key)}
                      className={`flex min-h-[76px] flex-col items-center justify-center gap-1 rounded-xl border px-1 text-center text-xs font-medium ${
                        chosen[0] === o.key ? 'border-primary-500 bg-primary-50 text-primary-900'
                          : 'border-neutral-300 bg-white text-neutral-700'}`}>
                <span aria-hidden className={`text-lg leading-none ${lit ? 'text-warning-500' : 'text-neutral-300'}`}>
                  {'★'.repeat(stars)}
                </span>
                {o.label}
              </button>
            )
          })}
        </div>
      ) : (
      <ul className="mt-3 flex flex-col gap-2">
        {q.options.map((o) => {
          const picked = chosen.includes(o.key)
          return (
            <li key={o.key}>
              <button type="button" onClick={() => toggle(o.key)}
                      aria-pressed={picked}
                      className={
                        'flex min-h-[60px] w-full items-center gap-3 rounded-xl border px-4 py-2 text-left text-base transition-colors ' +
                        (picked
                          ? 'border-primary-500 bg-primary-50 font-medium text-primary-900'
                          : 'border-neutral-300 bg-white text-neutral-800 hover:border-neutral-400')
                      }>
                <span className={
                  'flex h-6 w-6 shrink-0 items-center justify-center border ' +
                  (multi ? 'rounded' : 'rounded-full') + ' ' +
                  (picked ? 'border-primary-600 bg-primary-600 text-white'
                          : 'border-neutral-300')
                }>
                  {picked && <Check className="h-4 w-4" aria-hidden />}
                </span>
                {o.label}
              </button>
            </li>
          )
        })}
      </ul>
      )}

      <ErrorNote error={submit.error} />

      <div className="mt-5 flex items-center justify-between gap-2">
        <button type="button" className={`${secondaryButton} min-h-[48px] px-5 text-base`} disabled={index === 0}
                onClick={() => setIndex((i) => i - 1)}>
          Back
        </button>
        {last ? (
          <button type="button" className={`${primaryButton} min-h-[48px] px-6 text-base`}
                  disabled={!answeredAll || submit.isPending}
                  onClick={() => { if (!submit.isPending) submit.mutate() }}>
            {submit.isPending ? 'Marking…' : 'Finish'}
          </button>
        ) : (
          <button type="button" className={`${primaryButton} min-h-[48px] px-6 text-base`}
                  disabled={chosen.length === 0 && !feedback}
                  onClick={() => setIndex((i) => i + 1)}>
            {chosen.length === 0 && feedback ? 'Skip' : 'Next'}
          </button>
        )}
      </div>
      {last && !answeredAll && (
        <p className="mt-2 text-right text-sm text-neutral-500">
          Every question with a right answer needs an answer before you can finish.
        </p>
      )}
    </div>
  )
}

interface SessionChoice {
  id: string; delivery_no: string; title: string; session_date: string
  start_time: string | null; end_time: string | null; location_text: string | null
}
interface JoinOut {
  joined: SessionChoice | null; added: boolean; choices: SessionChoice[]; note: string | null
}

function sessionLine(d: SessionChoice): string {
  const hhmm = (t: string | null) => (t ? t.slice(0, 5) : null)
  const times = [hhmm(d.start_time), hhmm(d.end_time)].filter(Boolean).join('–')
  return [d.title, times || null, d.location_text].filter(Boolean).join(' · ')
}

/** Whether scanning the code put this person on the session's roster. */
function RosterNote({ join, got, onPick }: {
  join: { isPending: boolean; isError: boolean }
  got: JoinOut | null
  onPick?: (deliveryId: string) => void
}) {
  if (join.isError) {
    return (
      <p className="mb-3 rounded-lg bg-warning-50 px-3 py-2 text-sm text-warning-800">
        You could not be added to the session roster. Take the quiz anyway, and tell the
        person running the course so they can add you.
      </p>
    )
  }
  if (!got) return null
  if (got.joined) {
    return (
      <p className="mb-3 flex items-start gap-2 rounded-lg bg-success-50 px-3 py-2 text-sm text-success-800">
        <UserCheck className="mt-px h-4 w-4 shrink-0" aria-hidden />
        <span>
          {got.added ? 'You have been added to the roster for ' : 'You are on the roster for '}
          <span className="font-medium">{sessionLine(got.joined)}</span>.
        </span>
      </p>
    )
  }
  if (got.choices.length > 0 && onPick) {
    return (
      <div className="mb-4 rounded-xl border border-neutral-200 bg-white p-3">
        <p className="mb-2 text-sm font-medium text-neutral-800">Which session are you in?</p>
        <p className="mb-2 text-sm text-neutral-500">{got.note}</p>
        <ul className="flex flex-col gap-1.5">
          {got.choices.map((d) => (
            <li key={d.id}>
              <button type="button" disabled={join.isPending} onClick={() => onPick(d.id)}
                      className="min-h-[44px] w-full rounded-lg border border-neutral-300 px-3 text-left text-sm text-neutral-800 hover:border-primary-500 disabled:opacity-50">
                {sessionLine(d)}
              </button>
            </li>
          ))}
        </ul>
      </div>
    )
  }
  return got.note ? <p className="mb-3 text-sm text-neutral-500">{got.note}</p> : null
}

/**
 * The result, with every wrong answer explained.
 *
 * A quiz that only says you failed is a filter. The explanation is the reason
 * this is worth running at the end of a session at all.
 */
function ResultView({ attempt, quizId, documentId }: {
  attempt: Attempt; quizId: string; documentId: string | null
}) {
  const navigate = useNavigate()
  const wrong = attempt.marked.filter((m) => !m.correct)
  // ★ UAT 16 TC-09: nothing in it was marked, so there is no score to show.
  const feedbackOnly = attempt.points_possible === 0

  return (
    <div className="mx-auto max-w-xl p-4">
      <div className={
        'rounded-xl p-5 text-center ' +
        (attempt.passed ? 'bg-success-50' : 'bg-warning-50')
      }>
        {feedbackOnly ? (
          <>
            <p className="text-lg font-semibold text-success-700">Thank you</p>
            <p className="mt-1 text-sm text-neutral-600">
              Your feedback has been submitted. These questions are not marked.
            </p>
          </>
        ) : (
          <>
            <p className={`font-mono text-4xl font-bold tabular-nums ${
              attempt.passed ? 'text-success-700' : 'text-warning-700'}`}>
              {Math.round(Number(attempt.score_percent))}%
            </p>
            <p className={`mt-1 text-sm font-semibold ${
              attempt.passed ? 'text-success-700' : 'text-warning-700'}`}>
              {attempt.passed ? 'Passed' : `Not this time — the pass mark is ${attempt.pass_mark_percent}%`}
            </p>
            <p className="mt-0.5 text-sm text-neutral-600">
              {attempt.points_scored} of {attempt.points_possible} points
            </p>
          </>
        )}
        {/* ★ Round 6: passing the quiz does not pass the course. The person
            running the session marks the pass, and the certificate is issued
            when they close it. */}
        {attempt.passed && documentId && (
          <Link to={`/documents/${documentId}`}
                className="mt-2 inline-block text-sm font-semibold text-primary-700 hover:underline">
            Back to the document — you can sign it now
          </Link>
        )}
        {/* ★ Only an attempt taken at a session reaches a roster; one taken
            outside any session is a practice run and says so. */}
        {attempt.passed && !documentId && attempt.delivery_id && (
          <p className="mt-2 text-sm text-neutral-600">
            {feedbackOnly ? 'Your answers are' : 'Your pass is'} on the session roster. The person
            running the session confirms it, and your certificate is issued when they close the session.
          </p>
        )}
        {attempt.passed && !documentId && !attempt.delivery_id && (
          <p className="mt-2 text-sm text-neutral-600">
            This was not taken at a training session, so it is not on any roster and does not
            issue a certificate. Scan the code at the session to count it.
          </p>
        )}
      </div>

      {wrong.length > 0 && (
        <>
          <SectionTitle className="mb-2 mt-5">What to look at again</SectionTitle>
          <ul className="flex flex-col gap-2">
            {wrong.map((m) => (
              <li key={m.question_id}>
                <Card>
                  <p className="text-sm font-medium text-neutral-900">{m.prompt}</p>
                  <p className="mt-1 text-xs text-neutral-600">
                    You answered {m.your_answer.join(', ') || '—'};
                    the answer is {m.right_answer.join(', ')}.
                  </p>
                  {m.explanation && (
                    <p className="mt-1.5 rounded-lg bg-neutral-50 px-3 py-2 text-sm text-neutral-700">
                      {m.explanation}
                    </p>
                  )}
                </Card>
              </li>
            ))}
          </ul>
        </>
      )}

      <div className="mt-5 flex justify-center gap-2">
        {!attempt.passed && (
          <button type="button" className={primaryButton}
                  onClick={() => window.location.reload()}>
            Try again
          </button>
        )}
        <button type="button" className={secondaryButton}
                onClick={() => navigate(`/quizzes`)}>
          Done
        </button>
      </div>
      <p className="mt-3 text-center text-xs text-neutral-500">
        Every attempt is kept — a trainer can see which question the room found
        hardest, which is the useful part.
      </p>
      <input type="hidden" value={quizId} readOnly />
    </div>
  )
}

// ── Authoring ────────────────────────────────────────────────────────────────

export function EditQuizPage() {
  const { id = '' } = useParams()
  const queryClient = useQueryClient()

  const quiz = useQuery({
    queryKey: ['quiz', id],
    queryFn: () => api.get<Quiz>(`/api/v1/quizzes/${id}`),
  })
  // The authoring endpoint, named so it cannot be wired into the taking view
  // by accident.
  const questions = useQuery({
    queryKey: ['quiz-key', id],
    queryFn: () => api.get<AuthorQuestion[]>(`/api/v1/quizzes/${id}/answer-key`),
  })
  const [draft, setDraft] = useState<AuthorQuestion[] | null>(null)
  const rows = draft ?? questions.data ?? []

  const save = useMutation({
    mutationFn: () => api.put(`/api/v1/quizzes/${id}/questions`, {
      questions: rows.map((q) => ({
        prompt: q.prompt, kind: q.kind, options: q.options,
        correct: q.correct, explanation: q.explanation, points: q.points,
      })),
    }),
    onSuccess: () => {
      setDraft(null)
      queryClient.invalidateQueries({ queryKey: ['quiz-key', id] })
      queryClient.invalidateQueries({ queryKey: ['quizzes'] })
    },
  })

  const set = (i: number, patch: Partial<AuthorQuestion>) =>
    setDraft(rows.map((r, k) => k === i ? { ...r, ...patch } : r))

  const [presenting, setPresenting] = useState(false)
  const link = quiz.data?.qr_token
    ? `${window.location.origin}/qr/${quiz.data.qr_token}` : null

  return (
    <div className="p-4">
      <PageHeader title={quiz.data?.title ?? 'Quiz'}
                  subtitle={rows.length > 0 && rows.every((r) => isFeedback(r.kind))
                    ? 'Course feedback only, not marked'
                    : `Pass at ${quiz.data?.pass_mark_percent ?? 80}%`} />

      {/* The code is shown on its own, never on this page.
          This is the authoring view: the questions and their answers are below.
          Putting the code here meant projecting the code meant projecting the
          answer key — which is what the second acceptance round caught. */}
      {link && (
        <Card className="mb-4">
          <p className="flex items-center gap-1.5 text-sm font-semibold text-neutral-900">
            <QrCode className="h-4 w-4 text-neutral-400" aria-hidden />
            The code to put on the screen
          </p>
          <p className="mt-1 text-xs text-neutral-500">
            Opens on its own, with nothing else on it. The answers are on this
            page, so this page is not the one to put on the projector.
          </p>
          <button type="button" onClick={() => setPresenting(true)}
                  className={`${primaryButton} mt-2.5`}>
            Show the code to the room
          </button>
        </Card>
      )}

      {presenting && quiz.data && (
        <QuizCodeScreen quiz={quiz.data} onClose={() => setPresenting(false)} />
      )}

      <QuizResultsCards quizId={id} />

      <SectionTitle className="mb-2">Questions</SectionTitle>

      {rows.length === 0 && (
        <Empty>No questions yet. Add one below.</Empty>
      )}

      <ol className="flex flex-col gap-2">
        {rows.map((q, i) => (
          <li key={i}>
            <Card>
              <div className="flex items-start gap-2">
                <span className="mt-2.5 font-mono text-xs text-neutral-400">{i + 1}</span>
                <div className="grid min-w-0 flex-1 gap-2">
                  <Field label="Question">
                    <input className={inputClass} value={q.prompt}
                           onChange={(e) => set(i, { prompt: e.target.value })} />
                  </Field>
                  <Field label="Type">
                    <select className={inputClass} value={q.kind}
                            onChange={(e) => {
                              const kind = e.target.value
                              set(i, isFeedback(kind)
                                ? { kind, correct: [], options: [], points: 0, explanation: null }
                                : { kind, correct: [], points: q.points || 1,
                                    options: q.options.length >= 2 ? q.options
                                      : [{ key: 'a', label: '' }, { key: 'b', label: '' }] })
                            }}>
                      <optgroup label="Marked">
                        <option value="single">One right answer</option>
                        <option value="multi">Several right answers</option>
                        <option value="true_false">True or false</option>
                      </optgroup>
                      <optgroup label="Course feedback — not marked">
                        <option value="rating">Rating, 1 to 4 stars</option>
                        <option value="likert">Excellent / Good / Average / Poor / N/A</option>
                        <option value="comment">Comment box</option>
                      </optgroup>
                    </select>
                  </Field>
                  {isFeedback(q.kind) ? (
                    <p className="rounded-lg bg-neutral-50 px-3 py-2 text-xs text-neutral-600">
                      {q.kind === 'rating' && '1 star Below Average · 2 stars Average · 3 stars Good · 4 stars Excellent. '}
                      {q.kind === 'likert' && 'Excellent · Good · Average · Poor · N/A. '}
                      {q.kind === 'comment' && 'A box for them to write in. '}
                      Not marked, no right answer, and it may be skipped; the answers are summed up above.
                    </p>
                  ) : (<>
                  <div>
                    <p className="mb-1 text-xs font-medium text-neutral-700">
                      Options — tick the right one{q.kind === 'multi' ? 's' : ''}
                    </p>
                    <ul className="flex flex-col gap-1">
                      {q.options.map((o, oi) => (
                        <li key={oi} className="flex items-center gap-2">
                          <input type={q.kind === 'multi' ? 'checkbox' : 'radio'}
                                 checked={q.correct.includes(o.key)}
                                 onChange={() => set(i, {
                                   correct: q.kind === 'multi'
                                     ? (q.correct.includes(o.key)
                                        ? q.correct.filter((c) => c !== o.key)
                                        : [...q.correct, o.key])
                                     : [o.key],
                                 })} />
                          <input className={`${inputClass} flex-1`} value={o.label}
                                 onChange={(e) => set(i, {
                                   options: q.options.map((x, xi) =>
                                     xi === oi ? { ...x, label: e.target.value } : x),
                                 })} />
                          <button type="button" aria-label="Remove option"
                                  onClick={() => set(i, {
                                    options: q.options.filter((_, xi) => xi !== oi),
                                    correct: q.correct.filter((c) => c !== o.key),
                                  })}
                                  className="rounded p-1.5 text-neutral-400 hover:text-danger-600">
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        </li>
                      ))}
                    </ul>
                    <button type="button" className={`${secondaryButton} mt-1.5`}
                            onClick={() => set(i, {
                              options: [...q.options, {
                                key: String.fromCharCode(97 + q.options.length),
                                label: '',
                              }],
                            })}>
                      <Plus className="h-3.5 w-3.5" aria-hidden />
                      Option
                    </button>
                  </div>
                  <Field label="Explanation"
                         hint="Shown when somebody gets it wrong — this is the teaching part">
                    <input className={inputClass} value={q.explanation ?? ''}
                           onChange={(e) => set(i, { explanation: e.target.value })} />
                  </Field>
                  </>)}
                </div>
                <button type="button" aria-label="Remove question"
                        onClick={() => setDraft(rows.filter((_, k) => k !== i))}
                        className="mt-1.5 rounded p-1.5 text-neutral-400 hover:bg-danger-50 hover:text-danger-600">
                  <Trash2 className="h-4 w-4" />
                </button>
              </div>
            </Card>
          </li>
        ))}
      </ol>

      <ErrorNote error={save.error} />

      <div className="mt-3 flex flex-wrap justify-between gap-2">
        <button type="button" className={secondaryButton}
                onClick={() => setDraft([...rows, {
                  id: '', seq: rows.length + 1, prompt: '', kind: 'single',
                  options: [{ key: 'a', label: '' }, { key: 'b', label: '' }],
                  correct: [], explanation: null, points: 1,
                }])}>
          <Plus className="h-4 w-4" aria-hidden />
          Add a question
        </button>
        <button type="button" className={primaryButton}
                disabled={draft === null || save.isPending}
                onClick={() => { if (!save.isPending) save.mutate() }}>
          {save.isPending ? 'Saving…' : 'Save the questions'}
        </button>
      </div>
      <p className="mt-2 text-right text-xs text-neutral-500">
        Questions cannot be changed once anybody has answered — their scores
        would stop meaning the same thing as everyone else&rsquo;s.
      </p>
    </div>
  )
}

/**
 * How everybody did on a quiz: the totals, the hardest questions, the course
 * feedback and who took it. On the quiz's edit page, and — ★ UAT 22 — on its
 * own read-only Results page, opened from the list.
 */
function QuizResultsCards({ quizId }: { quizId: string }) {
  const results = useQuery({
    queryKey: ['quiz-results', quizId],
    queryFn: () => api.get<Results>(`/api/v1/quizzes/${quizId}/results`),
  })
  return (
    <>
      {(results.data?.people ?? 0) > 0 && (results.data?.by_question.length ?? 0) > 0 && (
        <Card className="mb-4">
          <div className="flex flex-wrap gap-x-6 gap-y-2">
            <Stat label="Passed" value={`${results.data?.passed} of ${results.data?.people}`} />
            <Stat label="Average" value={`${results.data?.average_score ?? '—'}%`} />
            <Stat label="Attempts" value={String(results.data?.total_attempts ?? 0)} />
          </div>
          <SectionTitle className="mb-1 mt-3">Hardest questions</SectionTitle>
          <ul className="flex flex-col gap-1">
            {results.data?.by_question.slice(0, 3).map((row) => (
              <li key={row.question_id} className="flex items-baseline gap-2 text-sm">
                <span className={`font-mono font-semibold tabular-nums ${
                  row.got_it_wrong > 0 ? 'text-warning-700' : 'text-neutral-400'}`}>
                  {row.got_it_wrong}/{row.of}
                </span>
                <span className="min-w-0 flex-1 truncate text-neutral-700">{row.prompt}</span>
              </li>
            ))}
          </ul>
          <p className="mt-2 text-xs text-neutral-500">
            A question everybody got wrong is a gap in the training, not in the
            people.
          </p>
        </Card>
      )}

      {(results.data?.feedback ?? []).length > 0 && (results.data?.people ?? 0) > 0 && (
        <Card className="mb-4">
          <SectionTitle className="mb-2">Course feedback</SectionTitle>
          <ul className="flex flex-col gap-3">
            {results.data!.feedback!.map((f) => (
              <li key={f.question_id} className="text-sm">
                <p className="font-medium text-neutral-900">{f.prompt}</p>
                <p className="text-xs text-neutral-500">
                  {f.answered} of {f.of} answered{f.average !== null && ` · average ${f.average} stars`}
                </p>
                {f.counts.length > 0 && (
                  <ul className="mt-1 flex flex-wrap gap-1.5">
                    {f.counts.map((c) => (
                      <li key={c.key} className="rounded-full bg-neutral-100 px-2 py-0.5 text-xs text-neutral-700">
                        {c.label} <b className="tabular-nums">{c.count}</b>
                      </li>
                    ))}
                  </ul>
                )}
                {f.comments.length > 0 && (
                  <ul className="mt-1 flex flex-col gap-1 border-l-2 border-neutral-200 pl-2.5 text-neutral-700">
                    {f.comments.map((c, k) => <li key={k} className="whitespace-pre-wrap">{c}</li>)}
                  </ul>
                )}
              </li>
            ))}
          </ul>
        </Card>
      )}

      <WhoTookIt quizId={quizId} />
    </>
  )
}

/**
 * ★ UAT 22: the results of a quiz, read-only — nothing on this page changes
 * the quiz or shows its answers. For whoever may read the training register.
 */
export function QuizResultsPage() {
  const { id = '' } = useParams()
  const quiz = useQuery({
    queryKey: ['quiz', id],
    queryFn: () => api.get<Quiz>(`/api/v1/quizzes/${id}`),
  })
  const attempts = useQuery({
    queryKey: ['quiz-attempts', id],
    queryFn: () => api.get<AttemptRow[]>(`/api/v1/quizzes/${id}/attempts`),
  })
  return (
    <div className="p-4">
      <PageHeader title={quiz.data ? `Results: ${quiz.data.title}` : 'Quiz results'}
                  subtitle="Every attempt, by everyone who has taken it" />
      {quiz.isError && <LoadFailedNote what="this quiz" />}
      {attempts.isError && <ErrorNote error={attempts.error} />}
      {attempts.isPending && <p className="text-sm text-neutral-500">Loading…</p>}
      {attempts.data?.length === 0 && <Empty>Nobody has taken this quiz yet.</Empty>}
      <QuizResultsCards quizId={id} />
    </div>
  )
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <p className="text-xs text-neutral-500">{label}</p>
      <p className="font-mono text-lg font-bold tabular-nums text-neutral-900">{value}</p>
    </div>
  )
}

/**
 * The code, full screen, and nothing else.
 *
 * What gets projected. Deliberately carries the quiz title and the code and no
 * question — the authoring page has the answers on it, and showing the code
 * from there showed the class the answer key.
 */
interface AttemptRow {
  id: string; user_id: string | null; user_name: string
  submitted_at: string; score_percent: string; points_possible: number; passed: boolean
}

/**
 * Who took the quiz and how they did.
 *
 * The totals were on screen — how many passed, the average, the hardest
 * questions — and who was behind them was not. HSE reported it plainly: they
 * could not see the results of completed quizzes. The aggregate answers
 * "did the training land"; this answers "who still needs it", which is the
 * question that produces a training record.
 *
 * The endpoint has been there since the quiz was built and nothing called it.
 */
function WhoTookIt({ quizId }: { quizId: string }) {
  const attempts = useQuery({
    queryKey: ['quiz-attempts', quizId],
    queryFn: () => api.get<AttemptRow[]>(`/api/v1/quizzes/${quizId}/attempts`),
  })

  if (!attempts.data?.length) return null

  return (
    <Card className="mb-4">
      <SectionTitle className="mb-2">Who took it</SectionTitle>
      <ul className="flex flex-col gap-1">
        {attempts.data.map((a) => (
          <li key={a.id} className="flex flex-wrap items-baseline gap-x-2.5 text-sm">
            <span className="min-w-0 flex-1 text-neutral-800">{a.user_name}</span>
            {a.points_possible > 0 && (
              <span className="font-mono tabular-nums text-neutral-700">
                {Number(a.score_percent)}%
              </span>
            )}
            {a.points_possible === 0 ? (
              <span className="rounded-full bg-neutral-100 px-2.5 py-0.5 text-[11px] font-semibold text-neutral-600">
                Submitted
              </span>
            ) : (
              <span className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${
                a.passed ? 'bg-success-50 text-success-700' : 'bg-danger-50 text-danger-700'}`}>
                {a.passed ? 'Passed' : 'Did not pass'}
              </span>
            )}
            <span className="text-xs text-neutral-500">{formatDate(a.submitted_at)}</span>
          </li>
        ))}
      </ul>
      <p className="mt-2 text-xs text-neutral-500">
        Every attempt is kept, not only the best one — a pass on the third go is
        a different training record from a pass on the first.
      </p>
    </Card>
  )
}


function QuizCodeScreen({ quiz, onClose }: { quiz: Quiz; onClose: () => void }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  return (
    <div className="fixed inset-0 z-50 flex flex-col items-center justify-center gap-6 bg-white p-6"
         role="dialog" aria-modal="true" aria-label="Scan to take the quiz">
      <h2 className="text-center text-2xl font-bold tracking-tight text-neutral-900">
        {quiz.title}
      </h2>
      <QrPanel token={quiz.qr_token} caption="Scan to take this quiz" size={280} />
      <p className="text-sm text-neutral-500">Answer on your own phone.</p>
      <button type="button" onClick={onClose} className={secondaryButton}>
        Done
      </button>
    </div>
  )
}

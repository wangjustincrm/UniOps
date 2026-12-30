/**
 * The assistant panel: a launcher button and a slide-over conversation.
 *
 * This component knows nothing about how answers are produced. The host app
 * passes `ask`, which is the only way out of here — so the shell package never
 * imports an app's API client, auth store, or base URL, and the same panel drops
 * into any of the seven front-ends.
 *
 * Two things it is opinionated about, both carried over from how the backend was
 * built:
 *
 *   - Every answer shows its evidence. A query the person can read, or the list
 *     of gates that were checked. An answer nobody can verify is worth little in
 *     a finance system, and the backend returns the receipt precisely so it can
 *     be shown.
 *   - A blocked document is split into what this person can fix and what they
 *     cannot. Sending someone to change a setting they have no access to is the
 *     failure this distinction exists to prevent, and burying it in prose would
 *     undo the work.
 *
 * It deliberately does not use the tab store: this is a global overlay, and
 * useTabStoreApi throws when there is no provider — which is exactly the case in
 * the iframe-embedded mode. The panel must not be the reason a page goes blank.
 */
import React from 'react'
import { createPortal } from 'react-dom'
import {
  AlertTriangle, Check, ChevronDown, Download, Loader2, MessageSquare, Send, Star, X,
} from 'lucide-react'
import { cn } from '../lib/cn'
import { formatDate } from '../lib/date'
import { buildHistory } from './history'
import { Markdown } from './markdown'
import type {
  AssistantCheck, AssistantContext, AssistantMessage, AssistantReply,
  AssistantSavedApi, AssistantSavedList, AssistantTurn,
} from './types'

export interface AssistantProps {
  /**
   * Sends one question. Throw to signal a transport/HTTP failure.
   *
   * `history` is the conversation so far, oldest first. It is what lets "it" and
   * "that one" resolve — someone who just asked about a PO and then asks who it
   * is with will not repeat the number.
   */
  ask: (
    message: string,
    context: AssistantContext,
    history: AssistantTurn[]
  ) => Promise<AssistantReply>
  /**
   * Lists what this person can actually be answered about. Called once when the
   * panel first opens; failures are swallowed, since not knowing the coverage is
   * no reason to block the conversation.
   *
   * Worth wiring up: the ontology covers purchasing and nothing else yet, so in
   * an app about something else the honest thing is to say so up front rather
   * than let someone discover it one refused question at a time.
   */
  describeScope?: () => Promise<string[]>
  /**
   * Downloads the answer's query as a workbook. Shown only on answers that ran
   * one, and only when supplied — an app without it simply has no button.
   *
   * Deliberately a user action rather than something the model can trigger:
   * nothing gets written to a file until a person has read the answer and
   * decided it is right.
   */
  exportQuery?: (query: Record<string, unknown>, question: string) => Promise<void>
  /**
   * The person's marked questions — the reports they ask for every week, kept
   * so asking again is one click instead of retyping. Omit it and the panel has
   * no star buttons and no Marked list.
   */
  saved?: AssistantSavedApi
  /** Where the user currently is. Re-read on every send, so keep it current. */
  context?: AssistantContext
  /** Shown once, above the first message. */
  greeting?: string
  className?: string
}

/** The server takes no longer a question. */
const MAX_QUESTION = 2000

const SUGGESTIONS = [
  'How many purchase orders do we have?',
  'Top 5 vendors by spend in the last 3 months',
  'Which invoices are still unmatched?',
]

let seq = 0
const nextId = () => `m${++seq}`

/** Inside another module's frame? Cross-origin access can throw: then yes. */
function isEmbedded(): boolean {
  try {
    return window.self !== window.top
  } catch {
    return true
  }
}

/**
 * Nothing on an embedded page: the page around it has its own Assistant button,
 * and two of them stood one above the other (ISS-0405, PORTAL.md UI-EMB-001).
 */
export function Assistant(props: AssistantProps) {
  return isEmbedded() ? null : <AssistantPanel {...props} />
}

function AssistantPanel({
  ask, describeScope, exportQuery, saved, context, greeting, className,
}: AssistantProps) {
  const [open, setOpen] = React.useState(false)
  const [messages, setMessages] = React.useState<AssistantMessage[]>([])
  const [draft, setDraft] = React.useState('')
  const [busy, setBusy] = React.useState(false)
  const [scope, setScope] = React.useState<string[] | null>(null)
  const marked = useMarked(saved, open)
  // The examples are for someone with no questions of their own (ISS-0103):
  // under a Marked list they looked like more marked questions. While that list
  // is still loading it is not known which applies, so neither is shown yet.
  const showSuggestions =
    !saved || (marked.list ? marked.list.items.length === 0 : !!marked.loadError)
  const [showMarked, setShowMarked] = React.useState(false)
  const listRef = React.useRef<HTMLDivElement>(null)
  const inputRef = React.useRef<HTMLTextAreaElement>(null)

  // The launcher floats over the bottom-right corner of every page. While it is
  // mounted, tokens.css leaves room under each page's scrolling content so the
  // last row (Edit / Delete, a pager) can scroll clear of it (ISS-0306).
  React.useEffect(() => {
    const root = document.documentElement
    root.setAttribute('data-assistant-launcher', '')
    return () => root.removeAttribute('data-assistant-launcher')
  }, [])

  React.useEffect(() => {
    if (open) inputRef.current?.focus()
  }, [open])

  React.useEffect(() => {
    if (!open || !describeScope || scope) return
    let live = true
    describeScope()
      .then((s) => { if (live) setScope(s) })
      .catch(() => { /* coverage is a nicety; never block on it */ })
    return () => { live = false }
  }, [open, describeScope, scope])

  React.useEffect(() => {
    listRef.current?.scrollTo({ top: listRef.current.scrollHeight, behavior: 'smooth' })
  }, [messages, busy])

  // Escape closes, but only when nothing is in flight — losing an answer that
  // is already paid for is worse than an extra click.
  React.useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !busy) setOpen(false)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, busy])

  const send = React.useCallback(
    async (text: string) => {
      const question = text.trim()
      if (!question || busy) return
      setDraft('')
      // Snapshot before appending: the new question goes in `message`, not in
      // the history, or the model sees it twice.
      const priorTurns: AssistantTurn[] = buildHistory(messages)
      setMessages((m) => [...m, { id: nextId(), role: 'user', text: question }])
      setBusy(true)
      try {
        const reply = await ask(question, context ?? {}, priorTurns)
        setMessages((m) => [
          ...m,
          { id: nextId(), role: 'assistant', text: reply.answer, reply },
        ])
      } catch (err) {
        setMessages((m) => [
          ...m,
          {
            id: nextId(),
            role: 'assistant',
            error: true,
            text:
              err instanceof Error && err.message
                ? err.message
                : 'The assistant is unavailable right now.',
          },
        ])
      } finally {
        setBusy(false)
      }
    },
    [ask, context, busy, messages]
  )

  const panel = (
    <div
      className="fixed inset-0 z-[60] flex justify-end"
      role="dialog"
      aria-modal="true"
      aria-label="Assistant"
    >
      <button
        type="button"
        aria-label="Close assistant"
        className="flex-1 bg-inverse/20"
        onClick={() => !busy && setOpen(false)}
      />
      <div className="flex h-full w-full max-w-[26rem] flex-col border-l border-line bg-surface shadow-xl">
        <header className="flex items-center justify-between border-b border-line px-4 py-3">
          <div className="flex items-center gap-2">
            <MessageSquare className="h-4 w-4 text-accent" aria-hidden />
            <span className="text-sm font-semibold text-fg">Assistant</span>
          </div>
          <div className="flex items-center gap-1">
            {saved && messages.length > 0 && (
              // Mid-conversation the list is one click away rather than in the
              // way; on an empty panel it is shown inline instead.
              <button
                type="button"
                onClick={() => setShowMarked((v) => !v)}
                aria-expanded={showMarked}
                className="inline-flex items-center gap-1 rounded px-2 py-1 text-xs text-fg-secondary hover:bg-surface-sunken hover:text-fg"
              >
                <Star
                  className={cn('h-3.5 w-3.5', (marked.list?.items.length ?? 0) > 0 && 'fill-current text-warning-fg')}
                  aria-hidden
                />
                Marked{marked.list ? ` (${marked.list.items.length})` : ''}
              </button>
            )}
            <button
              type="button"
              onClick={() => setOpen(false)}
              disabled={busy}
              aria-label="Close" title="Close"
              className="rounded p-1 text-fg-muted hover:bg-surface-sunken hover:text-fg-secondary disabled:opacity-40"
            >
              <X className="h-4 w-4" aria-hidden />
            </button>
          </div>
        </header>

        {saved && messages.length > 0 && showMarked && (
          <div className="border-b border-line bg-surface-subtle px-4 py-3">
            <MarkedList
              marked={marked}
              disabled={busy}
              onAsk={(q) => {
                setShowMarked(false)
                send(q)
              }}
            />
          </div>
        )}

        <div ref={listRef} className="flex-1 space-y-3 overflow-y-auto px-4 py-4">
          {messages.length === 0 && (
            <div className="space-y-3">
              <p className="text-sm text-fg-secondary">
                {greeting ??
                  'Ask about purchasing data, or why a document is blocked. Answers come with the query or the checks behind them.'}
              </p>
              {scope && scope.length > 0 && (
                <p className="text-xs text-fg-muted">
                  I can currently answer about {scope.join(', ')}.
                </p>
              )}
              {saved && (
                <MarkedList marked={marked} disabled={busy} onAsk={send} hideWhenEmpty />
              )}
              {showSuggestions && (
                <div className="space-y-1.5">
                  {SUGGESTIONS.map((s) => (
                    <button
                      key={s}
                      type="button"
                      onClick={() => send(s)}
                      className="block w-full rounded-lg border border-line px-3 py-2 text-left text-xs text-fg-secondary transition-colors hover:border-accent hover:bg-accent-soft"
                    >
                      {s}
                    </button>
                  ))}
                </div>
              )}
            </div>
          )}

          {messages.map((m, i) => (
            <MessageRow
              key={m.id}
              message={m}
              marked={saved ? marked : undefined}
              exportQuery={exportQuery}
              // The question this answer came from, so the sheet can be headed
              // with it rather than with the entity name.
              question={i > 0 ? messages[i - 1].text : ''}
            />
          ))}

          {busy && (
            <div className="flex items-center gap-2 text-xs text-fg-muted">
              <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />
              Thinking…
            </div>
          )}
        </div>

        <form data-enter-submits
          className="border-t border-line p-3"
          onSubmit={(e) => {
            e.preventDefault()
            send(draft)
          }}
        >
          <div className="flex items-end gap-2">
            <textarea
              ref={inputRef}
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey) {
                  e.preventDefault()
                  send(draft)
                }
              }}
              rows={2}
              maxLength={MAX_QUESTION}
              placeholder="Ask a question…"
              className="flex-1 resize-none rounded-lg border border-line px-3 py-2 text-sm text-fg placeholder:text-fg-faint focus-visible:border-accent focus-visible:outline-none"
            />
            <button
              type="submit"
              disabled={busy || !draft.trim()}
              aria-label="Send" title="Send"
              className="mb-0.5 rounded-lg bg-accent-fill p-2 text-fg-on-accent-fill transition-colors hover:bg-accent-fill-hover disabled:pointer-events-none disabled:opacity-40"
            >
              <Send className="h-4 w-4" aria-hidden />
            </button>
          </div>
          {draft.length >= MAX_QUESTION && (
            <p role="status" className="mt-1 text-xs text-fg-muted">
              A question can be up to {MAX_QUESTION.toLocaleString('en-CA')} characters.
            </p>
          )}
        </form>
      </div>
    </div>
  )

  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        aria-label="Open assistant" title="Open assistant"
        className={cn(
          'fixed bottom-6 right-6 z-50 flex h-12 w-12 items-center justify-center rounded-full bg-accent-fill text-fg-on-accent-fill shadow-lg transition-colors hover:bg-accent-fill-hover focus-visible:outline-none focus-visible:shadow-[0_0_0_3px_rgba(10,124,124,0.25)]',
          open && 'hidden',
          className
        )}
      >
        <MessageSquare className="h-5 w-5" aria-hidden />
      </button>
      {open && typeof document !== 'undefined' && createPortal(panel, document.body)}
    </>
  )
}

function MessageRow({
  message, marked, exportQuery, question,
}: {
  message: AssistantMessage
  marked?: Marked
  exportQuery?: AssistantProps['exportQuery']
  question?: string
}) {
  if (message.role === 'user') {
    // A failed mark is reported where it was clicked (ISS-0062): shown only in
    // the Marked list, clicking an 11th star looked like nothing happened.
    const markError =
      marked?.error && marked.errorFor === message.text.trim() ? marked.error : null
    return (
      <div className="space-y-1">
        <div className="flex items-start justify-end gap-1">
          {marked && <MarkToggle marked={marked} question={message.text} />}
          <div className="max-w-[85%] rounded-lg rounded-br-sm bg-accent-fill px-3 py-2 text-sm text-fg-on-accent-fill">
            {message.text}
          </div>
        </div>
        {markError && (
          <p role="alert" className="text-right text-xs text-danger-fg">{markError}</p>
        )}
      </div>
    )
  }

  const reply = message.reply
  return (
    <div className="space-y-2">
      <div
        className={cn(
          'max-w-[92%] rounded-lg rounded-bl-sm px-3 py-2 text-sm',
          message.error
            ? 'whitespace-pre-wrap bg-danger-soft text-danger-fg'
            : 'bg-surface-sunken text-fg'
        )}
      >
        {/* Replies are Markdown (ISS-0012: "**Issued**" and raw "| … |" tables
            were shown as typed). Errors are our own text and stay plain. */}
        {message.error ? message.text : <AnswerText text={message.text} reply={reply} />}
      </div>
      {reply?.preflight && <GateList preflight={reply.preflight} />}
      {reply?.workflow && <Chain workflow={reply.workflow} />}
      {reply?.query && exportQuery && (
        <ExportButton query={reply.query} question={question ?? ''} run={exportQuery} />
      )}
      {reply && <Evidence reply={reply} />}
      {/* Several questions in one message: each part keeps its own receipt
          and export (ISS-0037, ISS-0069). */}
      {reply?.parts
        ?.map((part, i) => ({ part, i }))
        .filter(({ part }) => part.query || part.preflight || part.workflow || part.sources)
        .map(({ part, i }) => (
          <div key={i} className="space-y-1.5 border-l-2 border-line pl-2">
            <p className="text-2xs text-fg-muted">
              {i + 1}. {part.question}
            </p>
            {part.preflight && <GateList preflight={part.preflight} />}
            {part.workflow && <Chain workflow={part.workflow} />}
            {part.query && exportQuery && (
              <ExportButton query={part.query} question={part.question} run={exportQuery} />
            )}
            <Evidence reply={part} />
          </div>
        ))}
    </div>
  )
}

/**
 * The reply's text, with its background folded behind "More details" when the
 * server split it into layers. Folding is display only: `text` (the whole
 * answer) is what history and everything else keep using.
 *
 * Only the top-level layers apply. A reply of several parts is shown as one
 * text (`answer` holds them all); its parts add only their evidence and export
 * below it, so a part's own layers have no text of the part's to fold.
 *
 * Each message is its own instance, so every new answer starts folded.
 */
function AnswerText({ text, reply }: { text: string; reply?: AssistantReply }) {
  const [open, setOpen] = React.useState(false)
  const id = React.useId()
  const rows = resultRows(reply)
  const layers = reply?.layers
  if (!layers || !layers.more?.trim()) return <Markdown text={text} resultRows={rows} />

  return (
    <div className="space-y-2">
      <Markdown text={layers.shown} resultRows={rows} />
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        aria-controls={id}
        className="flex items-center gap-1 rounded text-xs text-fg-muted hover:text-fg-secondary focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-accent"
      >
        <ChevronDown
          className={cn('h-3 w-3 transition-transform', open && 'rotate-180')}
          aria-hidden
        />
        {open ? 'Hide details' : 'More details'}
      </button>
      <div id={id} hidden={!open}>
        {open && <Markdown text={layers.more} resultRows={rows} />}
      </div>
    </div>
  )
}

/**
 * How many rows the whole result of a reply has, when it says — what a table's
 * sort can be measured against (ISS-0111). Only a single query's answer says;
 * for anything else the table cannot know it holds every row.
 */
export function resultRows(reply: AssistantReply | undefined): number | null {
  const s = reply?.sources
  if (!reply?.query || !s || s.row_count == null) return null
  return s.truncated ? (s.total_rows ?? null) : s.row_count
}

function ExportButton({
  query, question, run,
}: {
  query: Record<string, unknown>
  question: string
  run: NonNullable<AssistantProps['exportQuery']>
}) {
  const [busy, setBusy] = React.useState(false)
  const [failed, setFailed] = React.useState(false)

  return (
    <div className="flex items-center gap-2">
      <button
        type="button"
        disabled={busy}
        onClick={async () => {
          setBusy(true)
          setFailed(false)
          try {
            await run(query, question)
          } catch {
            setFailed(true)
          } finally {
            setBusy(false)
          }
        }}
        className="inline-flex items-center gap-1.5 rounded-lg border border-line px-2.5 py-1 text-xs text-fg-secondary transition-colors hover:border-accent hover:text-accent disabled:opacity-50"
      >
        {busy ? (
          <Loader2 className="h-3 w-3 animate-spin" aria-hidden />
        ) : (
          <Download className="h-3 w-3" aria-hidden />
        )}
        {busy ? 'Preparing…' : 'Export to Excel'}
      </button>
      {failed && (
        <span className="text-xs text-danger-fg">Export failed — try again.</span>
      )}
    </div>
  )
}

/**
 * The gates, grouped by who can act on them.
 *
 * Splitting these two is the point of the whole preflight path: "add a vendor"
 * and "your department has no manager configured" are different sentences to the
 * person reading them, and only one of them is theirs to act on.
 */
function GateList({ preflight }: { preflight: NonNullable<AssistantReply['preflight']> }) {
  const failed = preflight.checks.filter((c) => !c.passed)
  if (failed.length === 0) return null
  const mine = failed.filter((c) => c.fixable_by_user)
  const theirs = failed.filter((c) => !c.fixable_by_user)

  return (
    <div className="space-y-2 rounded-lg border border-line p-3">
      {!preflight.complete && (
        <p className="flex items-start gap-1.5 text-xs text-warning-fg">
          <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0" aria-hidden />
          The approval engine could not be reached, so this list may be incomplete.
        </p>
      )}
      {mine.length > 0 && <GateGroup title="You can fix" checks={mine} tone="fixable" />}
      {theirs.length > 0 && (
        <GateGroup title="Not yours to fix" checks={theirs} tone="blocked" />
      )}
    </div>
  )
}

function GateGroup({
  title, checks, tone,
}: { title: string; checks: AssistantCheck[]; tone: 'fixable' | 'blocked' }) {
  return (
    <div className="space-y-1.5">
      <p
        className={cn(
          'text-2xs font-semibold uppercase tracking-wide',
          tone === 'fixable' ? 'text-accent' : 'text-danger-fg'
        )}
      >
        {title}
      </p>
      <ul className="space-y-1.5">
        {checks.map((c) => (
          <li key={c.id} className="flex items-start gap-2 text-xs text-fg-secondary">
            <span
              className={cn(
                'mt-0.5 shrink-0',
                tone === 'fixable' ? 'text-accent' : 'text-danger-fg'
              )}
              aria-hidden
            >
              {tone === 'fixable' ? '•' : '!'}
            </span>
            <span className="min-w-0">
              {c.message ?? c.id}
              {c.owner && tone === 'blocked' && (
                <span className="ml-1 text-fg-muted">(ask {c.owner})</span>
              )}
              {c.fix_route && (
                <a
                  href={c.fix_route}
                  className="ml-1 break-all text-accent underline underline-offset-2"
                >
                  open
                </a>
              )}
            </span>
          </li>
        ))}
      </ul>
    </div>
  )
}

/**
 * Where the document sits and how it got there.
 *
 * Shown inline rather than behind the evidence toggle: "who is it with" is the
 * answer to the question, not the working behind it.
 */
function Chain({ workflow }: { workflow: NonNullable<AssistantReply['workflow']> }) {
  const { current_step: current, history, steps_available: complete } = workflow
  if (!current && history.length === 0) return null

  return (
    <div className="space-y-2 rounded-lg border border-line p-3 text-xs">
      {!complete && (
        <p className="flex items-start gap-1.5 text-warning-fg">
          <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0" aria-hidden />
          The approval engine could not be reached, so the full chain is unknown —
          this is the recorded history only.
        </p>
      )}
      {current && (
        <div>
          <p className="text-2xs font-semibold uppercase tracking-wide text-accent">
            Waiting on
          </p>
          <p className="mt-0.5 text-fg">
            {/* A broadcast step has no named holder; it sits with the role. */}
            {current.approver_name ?? `whoever holds ${current.label}`}
            <span className="ml-1 text-fg-muted">({current.label})</span>
            {current.since && (
              <span className="ml-1 text-fg-muted">
                · since {formatDate(String(current.since))}
                {current.days_waiting != null && ` (${current.days_waiting} d)`}
              </span>
            )}
          </p>
        </div>
      )}
      {history.length > 0 && (
        <div>
          <p className="text-2xs font-semibold uppercase tracking-wide text-fg-muted">
            History
          </p>
          <ul className="mt-0.5 space-y-1">
            {history.map((e, i) => (
              <li key={i} className="text-fg-secondary">
                <span className="font-medium">{e.action ?? '—'}</span>
                {e.actor_name && <span> by {e.actor_name}</span>}
                {e.actor_role && <span className="text-fg-muted"> ({e.actor_role})</span>}
                {e.at && <span className="text-fg-muted"> · {formatDate(String(e.at))}</span>}
                {e.imported && <span className="text-fg-muted"> · imported from PMS</span>}
                {e.comment && (
                  <span className="block pl-3 text-fg-muted">“{e.comment}”</span>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}

/** Collapsed by default: available when someone wants to check, never in the way. */
function Evidence({ reply }: { reply: AssistantReply }) {
  const [open, setOpen] = React.useState(false)
  const s = reply.sources
  if (!reply.query && !s) return null
  // A workflow answer renders its chain inline; the toggle would only repeat it.
  if (reply.kind === 'workflow' && !reply.query) {
    return (
      <p className="text-xs text-fg-muted">
        {s?.document} · {s?.steps ?? 0} steps, {s?.events ?? 0} events
        {s?.complete === false && ' · chain incomplete'}
      </p>
    )
  }

  // Each kind of answer has different working behind it. Describing a workflow
  // reply as "query — 0 rows" was not just unhelpful, it was untrue: no query
  // ran, and zero rows implied a search that had found nothing. The same line
  // was appearing under every guide answer for the same reason, which is a poor
  // advertisement for a reply whose whole claim is that it was read off the
  // system rather than made up.
  const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`
  const summary =
    reply.kind === 'preflight'
      ? `${s?.document ?? 'document'} — ${reply.preflight?.checks.length ?? 0} checks`
      : reply.kind === 'workflow'
        ? `${s?.document ?? 'document'} — ${plural(s?.steps ?? 0, 'step')}, ${plural(
            s?.events ?? 0,
            'event',
          )}`
        : reply.kind === 'report_lineage'
          ? [
              s?.report ?? 'report',
              plural(s?.figures ?? 0, 'figure'),
              s?.mapping_rules != null ? plural(s.mapping_rules, 'mapping rule') : null,
              s?.complete === false ? 'partly unavailable' : null,
            ]
              .filter(Boolean)
              .join(' — ')
          : reply.kind === 'document_types'
            ? `${s?.document ?? 'document'} — ${plural(s?.types ?? 0, 'type')}`
            : reply.kind === 'modules'
              ? plural(s?.modules ?? 0, 'module')
              : reply.kind === 'producible'
                ? `recipe — ${plural(s?.levels_deep ?? 0, 'level')} deep`
                : reply.kind === 'document_chain'
                  ? `${s?.document ?? 'document'} — chain of ${plural(s?.documents ?? 0, 'document')}${
                      s?.complete === false ? ' (some not visible to you)' : ''}`
                : reply.kind === 'process'
                  // An approval chain or the rules: no query ran (ISS-0284).
                  ? `approval chain — ${s?.process ?? 'process'}${
                      s?.complete === false ? ' (not all could be read)' : ` — ${plural(s?.steps ?? 0, 'step')}`}`
                : reply.kind === 'rules'
                  ? `${s?.areas?.length ? `${s.areas.join(', ')} — ` : ''}${plural(s?.rules ?? 0, 'rule')}${
                      s?.complete === false ? ' (some could not be read)' : ''}`
                : `${s?.entity ?? 'query'} — ${
                    // "100 of 486 rows" — 100 alone read as the total (ISS-0013).
                    s?.truncated && s?.total_rows != null
                      ? `${s.row_count ?? 0} of ${plural(s.total_rows, 'row')}`
                      : `${plural(s?.row_count ?? 0, 'row')}${s?.truncated ? ' (first page)' : ''}`
                  }`

  // A toggle that opens to nothing read as broken: "Show evidence" became "Hide
  // evidence" over an empty space under a chain answer (ISS-0454). With nothing
  // more to show, the line is just the summary.
  const items = s?.items ?? []
  if (!reply.query && !reply.preflight && items.length === 0) {
    return <p className="text-xs text-fg-muted">Evidence · {summary}</p>
  }

  return (
    <div className="text-xs">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex items-center gap-1 text-fg-muted hover:text-fg-secondary"
      >
        <ChevronDown
          className={cn('h-3 w-3 transition-transform', open && 'rotate-180')}
          aria-hidden
        />
        {open ? 'Hide' : 'Show'} evidence · {summary}
      </button>
      {open && (
        <div className="mt-1.5 space-y-1.5">
          {reply.query && (
            <pre className="overflow-x-auto rounded border border-line bg-surface-subtle p-2 text-2xs leading-relaxed text-fg-secondary">
              {JSON.stringify(reply.query, null, 2)}
            </pre>
          )}
          {reply.preflight && (
            <ul className="space-y-0.5">
              {reply.preflight.checks.map((c) => (
                <li key={c.id} className="flex items-center gap-1.5 text-fg-secondary">
                  {c.passed ? (
                    <Check className="h-3 w-3 shrink-0 text-success-fg" aria-hidden />
                  ) : (
                    <X className="h-3 w-3 shrink-0 text-danger-fg" aria-hidden />
                  )}
                  <span className="font-mono text-2xs">{c.id}</span>
                  <span className="text-fg-muted">{c.layer}</span>
                </li>
              ))}
            </ul>
          )}
          {items.length > 0 && (
            <ul className="space-y-0.5" aria-label="Documents in this answer">
              {items.map((it, i) => (
                <li key={i} className="text-fg-secondary">
                  <span className="text-fg-muted">{it.kind}</span>{' '}
                  {it.not_visible ? (
                    <span className="text-fg-muted">— not visible to you</span>
                  ) : it.more ? (
                    <span className="text-fg-muted">— {it.more} more not listed</span>
                  ) : (
                    <>
                      <span className="font-mono text-2xs">{it.number}</span>
                      {it.status && <span className="text-fg-muted"> · {it.status}</span>}
                    </>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  )
}

// ── Marked questions ──────────────────────────────────────────────────────────

interface Marked {
  list: AssistantSavedList | null
  /** A mark/unmark in flight; every control waits on it. */
  pending: boolean
  /** The first load of the list is in flight. */
  loading: boolean
  /** Why the list could not be loaded, if it could not. */
  loadError: string | null
  /** Why the last mark/unmark failed, if it did. */
  error: string | null
  /** The question whose star that failure belongs to (null: the list's own X). */
  errorFor: string | null
  find: (question: string) => string | undefined
  add: (question: string) => Promise<void>
  remove: (id: string, question?: string) => Promise<void>
  reload: () => void
}

const messageOf = (err: unknown, fallback: string) =>
  err instanceof Error && err.message ? err.message : fallback

/** Loaded the first time the panel opens, then kept from each call's reply. */
function useMarked(api: AssistantSavedApi | undefined, open: boolean): Marked {
  const [list, setList] = React.useState<AssistantSavedList | null>(null)
  const [loading, setLoading] = React.useState(false)
  const [loadError, setLoadError] = React.useState<string | null>(null)
  const [attempt, setAttempt] = React.useState(0)
  const [pending, setPending] = React.useState(false)
  const [error, setError] = React.useState<string | null>(null)
  const [errorFor, setErrorFor] = React.useState<string | null>(null)

  React.useEffect(() => {
    if (!api || !open || list) return
    let live = true
    setLoading(true)
    setLoadError(null)
    api.list()
      .then((l) => { if (live) setList(l) })
      // Said, not swallowed (ISS-0062): a silent failure left every star
      // disabled with nothing to say why, which read as "marking is broken".
      .catch((err) => {
        if (live) setLoadError(messageOf(err, 'Could not load your marked questions.'))
      })
      .finally(() => { if (live) setLoading(false) })
    return () => { live = false }
  }, [api, open, list, attempt])

  const run = React.useCallback(
    async (call: () => Promise<AssistantSavedList>, about: string | null) => {
      if (pending) return
      setPending(true)
      setError(null)
      setErrorFor(null)
      try {
        setList(await call())
        setLoadError(null)
      } catch (err) {
        setError(messageOf(err, 'Could not update marked questions.'))
        setErrorFor(about)
      } finally {
        setPending(false)
      }
    },
    [pending]
  )

  return {
    list,
    pending,
    loading,
    loadError,
    error,
    errorFor,
    // Same normalisation the server applies, so a question marked with a
    // trailing space still shows as marked.
    find: (q) => list?.items.find((i) => i.question === q.trim())?.id,
    add: (q) => run(() => api!.add(q.trim()), q.trim()),
    remove: (id, q) => run(() => api!.remove(id), q?.trim() ?? null),
    reload: () => setAttempt((n) => n + 1),
  }
}

function MarkToggle({ marked, question }: { marked: Marked; question: string }) {
  const id = marked.find(question)
  const full = !id && !!marked.list && marked.list.items.length >= marked.list.limit
  const label = id
    ? 'Unmark this question'
    : full
      ? `You can keep ${marked.list?.limit} marked questions — unmark one first`
      : 'Mark this question to ask again later'
  return (
    <button
      type="button"
      // Not disabled when full: clicking still goes to the server, whose
      // refusal is shown next to this star. Disabling would hide why. Not
      // disabled when the list failed to load either: marking returns the
      // whole list, so the first click also repairs it (ISS-0062).
      disabled={marked.pending || marked.loading}
      onClick={() => (id ? marked.remove(id, question) : marked.add(question))}
      aria-label={label}
      aria-pressed={!!id}
      title={label}
      className="mt-1.5 shrink-0 rounded p-1 text-fg-muted hover:bg-surface-sunken hover:text-warning-fg disabled:opacity-40"
    >
      <Star className={cn('h-3.5 w-3.5', id && 'fill-current text-warning-fg')} aria-hidden />
    </button>
  )
}

function MarkedList({
  marked, disabled, onAsk, hideWhenEmpty,
}: {
  marked: Marked
  disabled: boolean
  onAsk: (question: string) => void
  hideWhenEmpty?: boolean
}) {
  const items = marked.list?.items ?? []
  if (hideWhenEmpty && items.length === 0 && !marked.error && !marked.loadError) return null
  return (
    <div className="space-y-1.5">
      <p className="text-2xs font-semibold uppercase tracking-wide text-fg-muted">
        Marked questions
        {marked.list && (
          <span className="ml-1 font-normal normal-case tracking-normal text-fg-muted">
            {items.length}/{marked.list.limit}
          </span>
        )}
      </p>
      {!marked.list && marked.loadError && (
        <p className="text-xs text-danger-fg">
          Could not load your marked questions: {marked.loadError}{' '}
          <button
            type="button"
            onClick={marked.reload}
            className="text-accent underline underline-offset-2"
          >
            Try again
          </button>
        </p>
      )}
      {marked.list && items.length === 0 && !marked.error && (
        <p className="text-xs text-fg-muted">
          None yet. Click the star next to a question you ask often.
        </p>
      )}
      <ul className="space-y-1">
        {items.map((i) => (
          <li key={i.id} className="flex items-start gap-1">
            <button
              type="button"
              disabled={disabled}
              onClick={() => onAsk(i.question)}
              title="Ask this again"
              className="block min-w-0 flex-1 rounded-lg border border-line bg-surface px-3 py-2 text-left text-xs text-fg-secondary transition-colors hover:border-accent hover:bg-accent-soft disabled:opacity-50"
            >
              {i.question}
            </button>
            <button
              type="button"
              disabled={marked.pending}
              onClick={() => marked.remove(i.id)}
              aria-label={`Unmark: ${i.question}`}
              title="Unmark"
              className="mt-1 shrink-0 rounded p-1 text-fg-muted hover:bg-surface-sunken hover:text-fg-secondary disabled:opacity-40"
            >
              <X className="h-3.5 w-3.5" aria-hidden />
            </button>
          </li>
        ))}
      </ul>
      {marked.error && <p className="text-xs text-danger-fg">{marked.error}</p>}
    </div>
  )
}

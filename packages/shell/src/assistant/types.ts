/**
 * Shapes returned by POST /assistant/chat.
 *
 * The panel is deliberately ignorant of how the answer was produced — it takes
 * an `ask` function from the host app, so this package never learns any app's
 * API client, auth store, or base URL.
 */

/** One gate from a preflight result. */
export interface AssistantCheck {
  id: string
  /** field | rule | config — which service owns the gate. */
  layer: string
  passed: boolean
  message: string | null
  /** The distinction the whole panel is built around: yours to fix, or not. */
  fixable_by_user: boolean
  owner: string | null
  fix_route: string | null
}

export interface AssistantPreflight {
  doc_type: string
  doc_id: string
  document_number: string | null
  action: string
  allowed: boolean
  /** false when the approval engine could not be reached — the list is partial. */
  complete: boolean
  checks: AssistantCheck[]
}

export interface AssistantSources {
  entity?: string
  /** How many kinds a document-types answer covered. */
  types?: number
  /** How many modules a system-overview answer covered. */
  modules?: number
  /** The report a lineage answer explained, and how much of it was readable. */
  report?: string
  figures?: number
  mapping_rules?: number | null
  /** Recipe levels walked for a "how many can we make" answer. */
  levels_deep?: number
  /** Documents a requisition-to-payment chain answer names. */
  documents?: number
  row_count?: number
  truncated?: boolean
  /** When truncated: how many rows the query really matched. */
  total_rows?: number | null
  document?: string
  allowed?: boolean
  complete?: boolean
  status?: string | null
  steps?: number
  events?: number
  /** The kind(s) of document an approval-chain answer described. */
  process?: string
  /** How many rules a rules answer was read from, and their areas. */
  rules?: number
  areas?: string[]
  /**
   * What "Show evidence" lists when no query ran: a chain answer's documents,
   * one line each (ISS-0454: the toggle opened to nothing).
   */
  items?: AssistantEvidenceItem[] | null
}

/** One line of the evidence list (AssistantSources.items). */
export interface AssistantEvidenceItem {
  kind: string
  number: string | null
  status?: string | null
  /** A layer of the chain this person may not see. */
  not_visible?: boolean
  /** How many more of this kind the chain holds than are listed. */
  more?: number
}

export type AssistantKind =
  | 'answer'
  | 'preflight'
  | 'workflow'
  | 'document_types'
  | 'process'
  | 'rules'
  | 'modules'
  | 'report_lineage'
  | 'producible'
  | 'document_chain'
  | 'recall'
  | 'me'
  | 'parts'
  /** "Which questions have I marked?" — the Marked list, read by the server. */
  | 'marked'
  | 'cannot_answer'
  | 'denied'

/** One step of an approval chain, as the engine defines it. */
export interface AssistantWorkflowStep {
  id?: string
  role?: string
  label?: string
}

/** One thing that has already happened to a document. */
export interface AssistantWorkflowEvent {
  step_idx: number | null
  action: string | null
  actor_name: string | null
  /** The role the person acted in — for a return or reject, the step's role. */
  actor_role: string | null
  comment: string | null
  /** Carried over from PMS when the document was migrated (not a comment). */
  imported?: boolean
  at: string | null
}

export interface AssistantWorkflow {
  doc_type: string
  document_number: string
  status: string | null
  steps: AssistantWorkflowStep[]
  /** false when the approval engine could not be reached — chain is unknown. */
  steps_available: boolean
  current_step: {
    role: string
    label: string
    /** null for a broadcast step: it is with whoever holds the role. */
    approver_name: string | null
    since: string | null
    /** Whole plant-local days since the step was reached, counted by the server. */
    days_waiting?: number | null
  } | null
  history: AssistantWorkflowEvent[]
}

export interface AssistantReply {
  answer: string
  kind: AssistantKind
  reason?: string | null
  /** The query that ran, when one did. Shown as the receipt. */
  query?: Record<string, unknown> | null
  preflight?: AssistantPreflight | null
  workflow?: AssistantWorkflow | null
  sources?: AssistantSources | null
  /**
   * A message that asked several things is answered part by part; `answer`
   * holds all of them, and each part keeps its own query and evidence.
   */
  parts?: AssistantReplyPart[] | null
  /** Parts of the message beyond the ones answered — not looked up. */
  not_looked_up?: string[] | null
  /**
   * The answer split for reading: `shown` (conclusion, steps, who, numbers,
   * dates, document numbers, tables) is always displayed, `more` (background,
   * reasons, rule numbers, examples) is folded behind "More details". Display
   * only: `answer` still holds the whole text, and everything that reuses the
   * answer (history, copying) reads `answer`. Absent, or `more` blank: the
   * answer is shown whole, as before.
   */
  layers?: AssistantAnswerLayers | null
}

/** See AssistantReply.layers. */
export interface AssistantAnswerLayers {
  shown: string
  more: string
}

/** One question of a message that asked several. */
export interface AssistantReplyPart extends AssistantReply {
  question: string
}

/** Where the person is, so "this PO" has a referent. */
export interface AssistantContext {
  app?: string
  route?: string
  doc_type?: string
  doc_id?: string
}

export interface AssistantMessage {
  id: string
  role: 'user' | 'assistant'
  text: string
  reply?: AssistantReply
  /** Set when the request itself failed, as opposed to the model declining. */
  error?: boolean
}

/** One prior turn sent back with a question, so follow-ups have a referent. */
export interface AssistantTurn {
  role: 'user' | 'assistant'
  text: string
  /** The query an assistant turn ran, if any — what a follow-up modifies. */
  query?: Record<string, unknown> | null
}

/** A question the person marked to ask again with one click. */
export interface AssistantSavedQuestion {
  id: string
  question: string
}

/** The person's marked questions, and how many they may keep (from the server). */
export interface AssistantSavedList {
  items: AssistantSavedQuestion[]
  limit: number
}

/**
 * The host app's way to the person's marked questions. Each call resolves to
 * the whole list as it now stands, so the panel never has to reconcile.
 * Throw with a readable message on failure — it is shown as-is.
 */
export interface AssistantSavedApi {
  list: () => Promise<AssistantSavedList>
  add: (question: string) => Promise<AssistantSavedList>
  remove: (id: string) => Promise<AssistantSavedList>
}

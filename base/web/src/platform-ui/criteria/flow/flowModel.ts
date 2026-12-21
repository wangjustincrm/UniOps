// A workflow as data (components.md §3): what FlowView, FlowList and the diagram draw. No library here: the diagram's
// library (React Flow) and its layout (dagre) are only in FlowCanvas.tsx, loaded when a diagram is shown.

/** A state: its key, label, the badge's tone, whether it is final, and its help text. The first state is where a
 *  record starts. */
export interface FlowState { key: string; label: string; tone?: string; final?: boolean; help?: string
  /** How many records stand here (those the reader may see), in words, and what a click on it does. */
  count?: { words: string; onOpen?: () => void } }

/** A transition: from one or several states to one. `who`: who may do it, in words; `sentence`: what it does
 *  (RuleSentence's words, from the server). */
export interface FlowTransition { id: string; label: string; from: string[]; to: string; who?: string; sentence?: string; system?: boolean }

/** What a person chose, on the diagram or in the list. */
export type FlowItem = { kind: 'state'; key: string } | { kind: 'transition'; id: string }

export interface FlowFlags {
  /** States no transition leads to (the first state, where records start, is never one). */
  noWayIn: Set<string>
  /** States that are not final and have no way out. */
  noWayOut: Set<string>
}

export const NO_WAY_IN = 'No transition leads here'
export const NO_WAY_OUT = 'No way out, and it is not final'

/** The start-up check's flags, as the server raises them (a warning; a refusal), shown on the diagram and the list. */
export function flowFlags(states: FlowState[], transitions: FlowTransition[]): FlowFlags {
  const into = new Set(transitions.map((t) => t.to))
  const outOf = new Set(transitions.flatMap((t) => t.from))
  return {
    noWayIn: new Set(states.slice(1).filter((s) => !into.has(s.key)).map((s) => s.key)),
    noWayOut: new Set(states.filter((s) => !s.final && !outOf.has(s.key)).map((s) => s.key)),
  }
}

/** The flags of one state, in words. */
export function flagWords(flags: FlowFlags, key: string): string[] {
  return [flags.noWayIn.has(key) ? NO_WAY_IN : null, flags.noWayOut.has(key) ? NO_WAY_OUT : null].filter((x): x is string => x !== null)
}

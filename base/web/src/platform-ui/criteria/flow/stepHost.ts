import type { RuleFieldInfo } from '../../identity/client'
import type { NewStep, Outlet, StepNode } from './stepModel'
import type { StepActionKind, StepStart } from './stepWords'

/** What the canvas and the outline are given: the steps, how they look, and every edit. Both draw from the same one, so
 *  what can be done on one can be done on the other. */
export interface StepHost {
  steps: StepNode | null
  start: StepStart
  fields: RuleFieldInfo[]
  kinds: StepActionKind[]
  readOnly: boolean
  isOpen: (n: StepNode) => boolean
  toggle: (n: StepNode) => void
  /** All lines of a check's criteria, not only the first ones. */
  showsAll: (id: string) => boolean
  toggleAll: (id: string) => void
  add: (at: Outlet, step: NewStep) => void
  edit: (id: string) => void
  duplicate: (id: string) => void
  earlier: (id: string) => void
  later: (id: string) => void
  remove: (id: string) => void
  /** What is wrong with a step, in words. */
  problems: ReadonlyMap<string, string[]>
  /** The step to bring to the person after an edit (`START_ID`: the start), once nothing covers it. */
  focus: { id: string; n: number } | null
  paused: boolean
}

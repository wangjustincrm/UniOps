import { childAt, type StepNode } from './stepModel'

// Where each card of the canvas goes (components.md §8): columns left to right, one per step on the way. Then runs on
// at its card's height, Otherwise goes below everything of Then: so no two cards and no two lines ever cross. Pure, from the
// cards' real heights (a tree needs no layout library).

export const CARD_W = 340
export const START_W = 168
export const COL_GAP = 56
export const ROW_GAP = 28
/** The ways out sit in rows at a card's foot, each this high, above this padding. */
export const OUTLET_ROW = 32
export const CARD_FOOT = 8
/** A line comes in this far down a card: level with its title. */
export const INLET_Y = 26
export const STUB_W = 140
export const STUB_H = 28
export const START_ID = 'start'
const GUESS = { check: 240, action: 124, start: 96 }

export interface Placement { id: string; x: number; y: number }
/** A line between two points; to a card (an arrow) or to a "Nothing happens". */
export interface FlowLine { key: string; x1: number; y1: number; x2: number; y2: number; quiet: boolean }
export interface StepLayout { cards: Placement[]; stubs: Placement[]; lines: FlowLine[]; width: number; height: number }

export function layoutSteps(steps: StepNode | null, heights: ReadonlyMap<string, number> = new Map()): StepLayout {
  const cards: Placement[] = [], stubs: Placement[] = [], lines: FlowLine[] = []
  let width = START_W, height = 0
  const line = (key: string, x1: number, y1: number, x2: number, y2: number, quiet = false) =>
    lines.push({ key, x1, y1, x2, y2, quiet })
  const stub = (key: string, x1: number, y1: number, x: number, y: number) => {
    stubs.push({ id: key, x, y: y - STUB_H / 2 })
    line(key, x1, y1, x, y, true)
    width = Math.max(width, x + STUB_W)
    return y + STUB_H / 2
  }
  /** Puts a step and all that follows it; gives the lowest point used. */
  const place = (n: StepNode, x: number, top: number): number => {
    const h = heights.get(n.id) ?? GUESS[n.kind]
    const right = x + CARD_W, next = right + COL_GAP
    cards.push({ id: n.id, x, y: top })
    width = Math.max(width, right)
    const foot = top + h - CARD_FOOT - OUTLET_ROW / 2
    if (n.kind === 'action') {
      if (!n.next) return top + h
      line(`${n.id}:next`, right, foot, next, top + INLET_Y)
      return Math.max(top + h, place(n.next, next, top))
    }
    const thenY = foot - OUTLET_ROW
    let low: number
    const then = childAt(n, 'then'), otherwise = childAt(n, 'otherwise')
    if (then) {
      line(`${n.id}:then`, right, thenY, next, top + INLET_Y)
      low = place(then, next, top)
    } else low = stub(`${n.id}:then`, right, thenY, next, thenY)
    if (otherwise) {
      const y = Math.max(low, top + h) + ROW_GAP
      line(`${n.id}:otherwise`, right, foot, next, y + INLET_Y)
      low = place(otherwise, next, y)
    } else low = stub(`${n.id}:otherwise`, right, foot, next, then ? Math.max(foot, low + ROW_GAP / 2 + STUB_H / 2) : foot)
    return Math.max(low, top + h)
  }
  const h = heights.get(START_ID) ?? GUESS.start
  const foot = h - CARD_FOOT - OUTLET_ROW / 2
  cards.push({ id: START_ID, x: 0, y: 0 })
  const first = START_W + COL_GAP
  if (steps) {
    line('start:next', START_W, foot, first, INLET_Y)
    height = Math.max(h, place(steps, first, 0))
  } else height = Math.max(h, stub('start:next', START_W, foot, first, foot))
  return { cards, stubs, lines, width, height }
}

/** The line itself: out to the right, and in from the left. `room`: what the round + and the arrow's tip take. */
export function linePath(l: FlowLine, room = 15): string {
  const x1 = l.x1 + room, x2 = l.x2 - (l.quiet ? 0 : room), bend = Math.max(18, (x2 - x1) / 2)
  return `M ${x1} ${l.y1} C ${x1 + bend} ${l.y1} ${x2 - bend} ${l.y2} ${x2} ${l.y2}`
}

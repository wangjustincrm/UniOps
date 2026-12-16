/**
 * URL → assistant context.
 *
 * This is what makes "why can't I submit this?" answerable without the person
 * typing a document number, so the cases that matter are the ones where it must
 * NOT guess: a list page and a /new form have no document, and reporting one
 * would point the assistant at whatever id happened to be in the URL.
 */
import { describe, it, expect } from 'vitest'
import { bottomBarLift, clearRowsLift, deriveContext } from './AssistantMount'

const ID = '7c1f2a3b-4d5e-4f60-8a91-b2c3d4e5f607'

describe('deriveContext', () => {
  it('always reports the app and the route', () => {
    expect(deriveContext('/dashboard')).toEqual({ app: 'epms', route: '/dashboard' })
  })

  it('picks up the document being viewed', () => {
    expect(deriveContext(`/pr/${ID}`)).toEqual({
      app: 'epms', route: `/pr/${ID}`, doc_type: 'pr', doc_id: ID,
    })
  })

  it.each(['po', 'gr', 'pa'])('handles /%s/<id>', (kind) => {
    const ctx = deriveContext(`/${kind}/${ID}`)
    expect(ctx.doc_type).toBe(kind)
    expect(ctx.doc_id).toBe(ID)
  })

  it('normalises the plural invoice route', () => {
    // The app routes invoices under /invoices but the backend entity is
    // singular; sending "invoices" would name something the ontology has never
    // heard of.
    expect(deriveContext(`/invoices/${ID}`).doc_type).toBe('invoice')
    expect(deriveContext(`/invoice/${ID}`).doc_type).toBe('invoice')
  })

  it('picks up agreements and agreement receipts (ISS-0068)', () => {
    expect(deriveContext(`/agreements/${ID}`)).toMatchObject({ doc_type: 'agreement', doc_id: ID })
    expect(deriveContext(`/receipts/${ID}`)).toMatchObject({ doc_type: 'agreement_receipt', doc_id: ID })
    expect(deriveContext(`/agreements/${ID}/edit`).doc_type).toBe('agreement')
  })

  it('keeps sub-routes of a document attached to that document', () => {
    expect(deriveContext(`/pr/${ID}/edit`).doc_id).toBe(ID)
  })

  it.each(['/pr', '/pr/new', '/pr/list', '/po/create', '/agreements/new', '/receipts/new'])(
    'reports no document for %s',
    (path) => {
      const ctx = deriveContext(path)
      expect(ctx.doc_id).toBeUndefined()
      expect(ctx.doc_type).toBeUndefined()
    }
  )

  it('ignores an id-shaped segment under an unrelated route', () => {
    const ctx = deriveContext(`/admin/users/${ID}`)
    expect(ctx.doc_id).toBeUndefined()
  })

  it('accepts an uppercase uuid', () => {
    expect(deriveContext(`/po/${ID.toUpperCase()}`).doc_id).toBe(ID.toUpperCase())
  })
})

describe('bottomBarLift (ISS-0227)', () => {
  const desktop = { width: 1440, height: 900 }
  const phone = { width: 360, height: 740 }

  it('stays put when no bar is on screen', () => {
    expect(bottomBarLift([], desktop)).toBe(0)
  })

  it('rises by the height of a review bar under the button', () => {
    // The PR / PO / PA review bar: fixed bottom-0 left-60 right-0, ~61px tall.
    expect(bottomBarLift([{ top: 839, right: 1440, height: 61 }], desktop)).toBe(61)
  })

  it('also on a phone, where the bar is taller because its buttons wrap', () => {
    expect(bottomBarLift([{ top: 620.4, right: 360, height: 119.6 }], phone)).toBe(120)
  })

  it('ignores a bottom bar that does not reach the button', () => {
    expect(bottomBarLift([{ top: 839, right: 900, height: 61 }], desktop)).toBe(0)
  })

  it('ignores a hidden bar', () => {
    expect(bottomBarLift([{ top: 0, right: 0, height: 0 }], desktop)).toBe(0)
  })
})

describe('clearRowsLift (ISS-0272)', () => {
  // The width it was reported at. The button's box at rest: x 1464-1512, y 728-776.
  const desktop = { width: 1536, height: 800 }
  const row = (top: number, right = 1480, height = 32, left = 300) =>
    ({ top, bottom: top + height, left, right, height })

  it('stays put when no form button is under it', () => {
    expect(clearRowsLift([], 0, desktop)).toBe(0)
  })

  it('rises above the Resolve Exception buttons when they are under it', () => {
    const lift = clearRowsLift([row(735)], 0, desktop)
    expect(lift).toBe(65)
    // 24px above the row, like above a review bar.
    expect(desktop.height - lift - 24).toBeLessThan(735)
  })

  it('also when only a corner of the row is under it', () => {
    expect(clearRowsLift([row(770)], 0, desktop)).toBe(30)
    expect(clearRowsLift([row(700)], 0, desktop)).toBe(100)
  })

  it('stays put while the row is above it or below the window edge', () => {
    expect(clearRowsLift([row(600)], 0, desktop)).toBe(0)
    expect(clearRowsLift([row(780)], 0, desktop)).toBe(0)
    expect(clearRowsLift([row(1200)], 0, desktop)).toBe(0)
  })

  it('ignores a row that ends left of it (a page with a right column)', () => {
    expect(clearRowsLift([row(735, 1160)], 0, desktop)).toBe(0)
  })

  it('ignores a row of a tab that is not on screen', () => {
    expect(clearRowsLift([{ top: 0, bottom: 0, left: 0, right: 0, height: 0 }], 0, desktop)).toBe(0)
  })

  it('goes on above the next row when it would land on that', () => {
    // Match Invoice: "Match to agreement", then "Cancel" under it.
    expect(clearRowsLift([row(735), row(690)], 0, desktop)).toBe(110)
    expect(clearRowsLift([row(690), row(735)], 0, desktop)).toBe(110)
  })

  it('starts from the review bar when one is shown', () => {
    expect(clearRowsLift([row(735)], 61, desktop)).toBe(61)
    expect(clearRowsLift([row(660)], 61, desktop)).toBe(140)
  })

  it('never leaves the window', () => {
    expect(clearRowsLift([row(10, 1480, 780)], 0, desktop)).toBe(0)
  })
})
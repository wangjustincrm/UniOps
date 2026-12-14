// The gallery stays complete: every component the library exports has a live sample, and every section renders.
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { expect, it } from 'vitest'

import { Gallery, SECTIONS } from '../gallery/Gallery'
import * as library from './index'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

/** Exports that start with a capital letter but draw nothing of their own. */
const NOT_VISUAL = ['ApiProblem', 'ClientRefusal', 'SessionStore', 'PlatformProvider', 'MessagesProvider', 'RouterProvider',
  'RecordSheetHostContext']

it('every visual component of the public entry is shown', () => {
  const components = Object.keys(library).filter((n) => /^[A-Z][a-z]/.test(n) && !NOT_VISUAL.includes(n)).sort()
  expect(components).toContain('RefPicker')
  expect(SECTIONS.flatMap((s) => s.shows).sort()).toEqual(components)
})

it('the full page and the phone page render with their sample rows', async () => {
  for (const view of ['full', 'phone'] as const) {
    const box = document.body.appendChild(document.createElement('div'))
    const root = createRoot(box)
    await act(async () => root.render(<Gallery view={view} />))
    await act(async () => { await new Promise((r) => setTimeout(r, 400)) })
    expect(box.textContent).toContain('CAT-001')
    if (view === 'full') expect(box.querySelectorAll('section[id].g-section').length).toBe(SECTIONS.length + 1)
    await act(async () => root.unmount())
    box.remove()
  }
})

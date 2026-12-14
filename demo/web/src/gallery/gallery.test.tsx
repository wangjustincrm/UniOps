// The gallery stays complete: every component base-ui exports has a live sample, and every section renders.
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, expect, it, vi } from 'vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import * as library from '@uniops/base-ui'
import { Gallery } from './Gallery'
import { SECTIONS } from './sections'
import { NOT_VISUAL } from './notVisual'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true
afterEach(() => vi.restoreAllMocks())

it('every visual component of base-ui is shown in exactly one section', () => {
  const components = Object.keys(library).filter((n) => /^[A-Z][a-z]/.test(n) && !NOT_VISUAL.includes(n)).sort()
  expect(components).toContain('ListPage')  // the rule's positive half: the scan sees the library
  const shown = SECTIONS.flatMap((s) => s.shows)
  expect(shown.filter((n, i) => shown.indexOf(n) !== i)).toEqual([])  // nothing in two sections
  expect([...shown].sort()).toEqual(components)
  for (const n of NOT_VISUAL) expect(Object.keys(library), n).toContain(n)  // no stale exemption
})

// It mounts ~105 live samples: measured 3.7-5.2 s under load, past vitest's 5 s default.
it('the whole gallery renders, one section element per section', async () => {
  vi.spyOn(globalThis, 'fetch').mockImplementation(async () => new Response('{"items":[],"total":0}', { status: 200 }))
  const box = document.body.appendChild(document.createElement('div'))
  const root = createRoot(box)
  await act(async () => root.render(<QueryClientProvider client={new QueryClient()}><Gallery /></QueryClientProvider>))
  await act(async () => { await new Promise((r) => setTimeout(r, 300)) })
  expect(box.querySelectorAll('section.g-section').length).toBe(SECTIONS.length)
  for (const s of SECTIONS) expect(box.querySelector(`#${s.id}`)?.textContent, s.id).toContain(s.title)
  await act(async () => root.unmount())
  box.remove()
}, 30000)

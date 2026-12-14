// The client half of the module boundary (CLASS_STRUCTURE §1.2; the server half is tests/architecture/test_modules.py):
// a module's screens never import another module's; only composition.ts and App.tsx know more than one.
import { readdirSync, readFileSync } from 'node:fs'
import { expect, it } from 'vitest'

import { categoryPage } from '../app/composition'

const APP = `${process.cwd()}/app/`                              // vitest runs in platform-web
const OWNER: Readonly<Record<string, string>> = { 'catalog.ts': 'catalog', 'notes.tsx': 'notes', 'requests.tsx': 'requests',
  'pages/RequestPage.tsx': 'requests', 'pages/CategoryPage.tsx': 'catalog', 'pages/CategoryComparePage.tsx': 'catalog',
  'sales.tsx': 'sales', 'pages/CustomerPage.tsx': 'sales' }
const SHARED = ['App.tsx', 'composition.ts', 'main.tsx', 'messages.ts']
const importsOf = (file: string) => [...readFileSync(APP + file, 'utf8').matchAll(/from '(\.[^']+)'/g)].map((m) => m[1])

it('every app file has an owner', () => {
  const files = [...readdirSync(APP).filter((f) => /\.tsx?$/.test(f)), ...readdirSync(APP + 'pages').map((f) => `pages/${f}`)]
  expect(files.sort()).toEqual([...Object.keys(OWNER), ...SHARED].sort())
})

it('catalog knows no other module, and the others take nothing from it but its generated contract', () => {
  for (const [file, owner] of Object.entries(OWNER)) {
    for (const path of importsOf(file)) {
      const name = path.replace(/^(\.\.?\/)+/, '')
      if (name.startsWith('gen/')) {
        if (owner === 'catalog') expect(name, file).not.toMatch(/gen\/(notes|requests)/)
      } else {
        const target = Object.keys(OWNER).find((f) => f.replace(/\.tsx?$/, '') === name)
        expect(target && OWNER[target], `${file} imports ${path}`).toBe(owner)
      }
    }
  }
})

it('everything composed is where its module asked for it', () => {
  expect(categoryPage.problems).toEqual([])
  expect(categoryPage.order.map((c) => (typeof c === 'string' ? c : c.name))).toEqual(['code', 'name', 'notes.text', 'active', 'updatedAt'])
})

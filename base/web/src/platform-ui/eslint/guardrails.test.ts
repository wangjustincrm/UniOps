// Planted-violation proofs of the guardrails preset: for EVERY rule group, one snippet that breaks it is reported and
// one that does the same job the library's way is clean (deny + admit), through ESLint's own Node API.
import { describe, expect, it } from 'vitest'
import { ESLint, type Linter } from 'eslint'
import tseslint from 'typescript-eslint'
import { checkCoreRules, GROUP_NAMES, guardrails, type GuardrailOptions } from './index.js'

const CWD = '/tmp'
const OPTIONS: GuardrailOptions = {
  shell: ['src/app/**'], features: ['src/features/**'], pages: ['src/pages/**'],
  library: { dir: 'src/lib-ui', alias: '~/lib-ui' },
}
function config(extra: Partial<GuardrailOptions> = {}): Linter.Config[] {
  return [
    { files: ['**/*.{ts,tsx}'], languageOptions: { parser: tseslint.parser as Linter.Parser, parserOptions: { ecmaFeatures: { jsx: true } } } },
    ...guardrails({ ...OPTIONS, ...extra }),
  ]
}
async function lint(file: string, code: string, extra: Partial<GuardrailOptions> = {}) {
  const eslint = new ESLint({ cwd: CWD, overrideConfigFile: true, overrideConfig: config(extra) })
  const [r] = await eslint.lintText(code, { filePath: `${CWD}/${file}` })
  return r.messages.map((m) => `${m.ruleId}: ${m.message}`)
}

const F = 'src/features/people/PeoplePage.tsx'
const many = (n: number) => Array.from({ length: n }, (_, i) => `export const a${i} = ${i}`).join('\n')

// group → [file, bad snippet, good snippet, a fragment of the bad snippet's message]
const PROOFS: Record<string, [string, string, string, string]> = {
  BUSINESS: ['src/lib-ui/patterns/X.tsx', "import { api } from '~/lib/api'", "import { cn } from '~/lib-ui/lib/cn'", 'must not import business code'],
  LIBRARY_LAYERS: ['src/lib-ui/primitives/X.tsx', "import { useCan } from '../patterns/permissions'", "import { cn } from '../lib/cn'", 'primitives are visual only'],
  SHELL: [F, "import { TabHost } from '@uniops/shell'", "import { Button } from '@uniops/base-ui'", 're-export @uniops/shell'],
  DATES: [F, "export const d = new Date('2026-01-01')", 'export const n = Date.now()', 'date cells and formatters'],
  RAW_CONTROLS: [F, 'export const A = () => <select />', 'export const A = () => <Select />', 'not a raw <select>'],
  RAW_TABLES: [F, 'export const A = () => <table />', 'export const A = () => <LocalTable />', 'not a raw table element'],
  RAW_FORMS: [F, 'export const A = () => <form />', 'export const A = () => <SchemaForm />', 'not a raw <form>'],
  RAW_SHEETS: [F, 'export const A = () => <Sheet />', 'export const A = () => <RecordSheet />', 'not a raw Sheet'],
  ROW_AND_PROMPT: [F, "export const f = () => window.confirm('Sure?')", "export const f = () => ask({ title: 'Sure?' })", 'not window.confirm'],
  EDIT_VERSION: [F, 'export const A = () => <Form onSubmit={() => save(record.version)} />', 'export const A = () => <Form onSubmit={() => save(edit.version)} />', 'versionOf(edit)'],
  DIRECT_REFETCH: [F, 'export const f = (q: { refetch: () => void }) => q.refetch()', 'export const f = (refresh: () => void) => refresh()', 'not refetch()'],
  AD_HOC_MESSAGES: [F, 'export const A = () => <p role="status">Saved</p>', 'export const A = () => <Callout>Saved</Callout>', 'not role="status"'],
  RAW_HEADINGS: [F, 'export const A = () => <h2>People</h2>', 'export const A = () => <Section title="People" />', 'not a raw heading'],
  FIXED_WIDTHS: [F, 'export const A = () => <Box className="w-[30rem]" />', 'export const A = () => <Box className="sm:w-[30rem]" />', 'No fixed wide width'],
  LIST_CELLS: [F, 'export const c = { cell: () => <DateCell value="x" /> }', "export const c = col.date('at', 'At')", 'col.date'],
  RAW_LAYOUT: [F, 'export const A = () => <div className="flex gap-2" />', 'export const A = () => <div className="mt-2" />', 'Lay out with Stack'],
  NO_TOAST_IMPORT: [F, "import { useToast } from '@uniops/base-ui'", "import { useNotices } from '@uniops/base-ui'", 'not a toast'],
  NO_RAW_OPEN_IMPORT: [F, "import { requestOpen } from '@uniops/base-ui'", "import { useOpenRecord } from '@uniops/base-ui'", 'useOpenRecord'],
  NO_RAW_SHEET_IMPORT: [F, "import { Sheet } from '@uniops/base-ui'", "import { RecordSheet } from '@uniops/base-ui'", 'not a raw Sheet'],
  NO_RAW_QUERY_IMPORT: [F, "import { useQuery } from '@tanstack/react-query'", "import { useQueryClient } from '@tanstack/react-query'", 'read with useRecord'],
  NO_RAW_ERROR_VIEW_IMPORT: [F, "import { ErrorView } from '@uniops/base-ui'", "import { QueryState } from '@uniops/base-ui'", 'QueryState'],
  NO_RAW_DIALOG_IMPORT: [F, "import { Dialog } from '@uniops/base-ui'", "import { FormDialog } from '@uniops/base-ui'", 'FormDialog'],
  MAX_LINES: [F, many(201), many(200), 'Maximum allowed is 200'],
}

describe('every rule group: a planted violation is reported, the library way is clean', () => {
  it('every group has its proof', () => {
    expect(Object.keys(PROOFS).sort()).toEqual([...GROUP_NAMES].sort())
    expect(GROUP_NAMES).toHaveLength(23)
  })
  for (const [group, [file, bad, good, says]] of Object.entries(PROOFS)) {
    it(`${group}: deny, then admit`, async () => {
      const denied = await lint(file, bad)
      expect(denied.some((m) => m.includes(says)), `${group}: ${JSON.stringify(denied)}`).toBe(true)
      expect(await lint(file, good)).toEqual([])
    })
  }
})

describe('which files carry which groups', () => {
  it('the app shell may import @uniops/shell and react-query, but renders no raw control', async () => {
    expect(await lint('src/app/Frame.tsx', "import { TabHost } from '@uniops/shell'\nimport { useQuery } from '@tanstack/react-query'")).toEqual([])
    expect((await lint('src/app/Frame.tsx', 'export const A = () => <select />')).join()).toContain('not a raw <select>')
  })

  it('any other app file: imports through the library, no raw control; the screen rules are not its business', async () => {
    expect((await lint('src/api.ts', "import { TabHost } from '@uniops/shell'")).join()).toContain('re-export @uniops/shell')
    expect(await lint('src/api.ts', "import { useQuery } from '@tanstack/react-query'\nexport const d = new Date()")).toEqual([])
  })

  it('a route-level page carries the lighter set: no DATES or RAW_HEADINGS, the rest yes', async () => {
    expect(await lint('src/pages/Home.tsx', 'export const A = () => <h2>{new Date().getFullYear()}</h2>')).toEqual([])
    expect((await lint('src/pages/Home.tsx', 'export const A = () => <table />')).join()).toContain('raw table element')
  })

  it('a test of a feature: the import rules of any app file, not the screen rules', async () => {
    const test = 'src/features/people/PeoplePage.test.tsx'
    expect(await lint(test, "import { useQuery } from '@tanstack/react-query'\nexport const A = () => <table><tr><td>{new Date().getDate()}</td></tr></table>")).toEqual([])
    expect((await lint(test, "import { TabHost } from '@uniops/shell'")).join()).toContain('re-export @uniops/shell')
  })

  it('the library outside its primitives renders no raw control; the primitives may', async () => {
    expect((await lint('src/lib-ui/patterns/X.tsx', 'export const A = () => <select />')).join()).toContain('not a raw <select>')
    expect(await lint('src/lib-ui/primitives/X.tsx', 'export const A = () => <select />')).toEqual([])
  })

  it('the library\'s identity screens: no raw control and no shell, like its patterns', async () => {
    expect((await lint('src/lib-ui/identity/X.tsx', 'export const A = () => <select />')).join()).toContain('not a raw <select>')
    expect((await lint('src/lib-ui/identity/X.tsx', "import { Button } from '@uniops/shell'\nexport const B = Button")).join()).toContain('re-export @uniops/shell')
    expect(await lint('src/lib-ui/identity/X.tsx', "import { Select } from '../primitives/Select'\nexport const A = () => <Select options={[]} value={null} onChange={() => {}} />")).toEqual([])
  })

  it('the import name of the library is the app\'s', async () => {
    const own = { ui: '@/platform-ui' }
    expect((await lint(F, "import { useToast } from '@/platform-ui'", own)).join()).toContain('from @/platform-ui, not a toast')
    expect(await lint(F, "import { useToast } from '@uniops/base-ui'", own)).toEqual([])
  })
})

describe('exemptions: named groups, named files, a reason', () => {
  const showcase = { exemptions: [{ files: ['src/features/showcase/**'], groups: ['RAW_TABLES'], why: 'draws a raw table on purpose' }] }
  it('lifts only the named group from only the named files', async () => {
    expect(await lint('src/features/showcase/Tables.tsx', 'export const A = () => <table />', showcase)).toEqual([])
    expect((await lint('src/features/showcase/Tables.tsx', 'export const A = () => <select />', showcase)).join()).toContain('not a raw <select>')
    expect((await lint(F, 'export const A = () => <table />', showcase)).join()).toContain('raw table element')
  })

  it('two exemptions on one file add up (a later block never brings back what an earlier one lifted)', async () => {
    const both = { exemptions: [
      { files: ['src/features/showcase/**'], groups: ['RAW_LAYOUT'], why: 'the showcase frame' },
      { files: ['src/features/showcase/Tables.tsx'], groups: ['RAW_TABLES'], why: 'a raw table on purpose' },
    ] }
    expect(await lint('src/features/showcase/Tables.tsx', 'export const A = () => <table className="flex gap-2" />', both)).toEqual([])
    expect((await lint('src/features/showcase/Other.tsx', 'export const A = () => <table className="flex gap-2" />', both)).join()).toContain('raw table element')
  })

  it('each group is its own rule, so a report names its group', async () => {
    expect(await lint(F, 'export const A = () => <table />')).toEqual([expect.stringMatching(/^guardrails\/raw-tables: /)])
  })

  it('reaches a test only when the test itself is named', async () => {
    const test = 'src/features/showcase/all.test.tsx'
    const groups = ['NO_TOAST_IMPORT', 'NO_RAW_SHEET_IMPORT', 'NO_RAW_OPEN_IMPORT']
    const named = { exemptions: [{ files: [test], groups, why: 'reads every export of the library' }] }
    const code = "import * as library from '@uniops/base-ui'\nexport const n = Object.keys(library)"
    expect((await lint(test, code)).join()).toContain('not a toast')  // deny: a namespace import takes useToast too
    expect(await lint(test, code, named)).toEqual([])
    const partly = { exemptions: [{ files: [test], groups: ['NO_TOAST_IMPORT'], why: 'only the toast' }] }
    expect((await lint(test, code, partly)).join()).toContain('RecordSheet')  // only the named group is lifted
    expect((await lint(test, "import { TabHost } from '@uniops/shell'", named)).join()).toContain('re-export @uniops/shell')  // only that group
  })

  it('refuses an exemption without its reason, or of a group that does not exist', () => {
    expect(() => guardrails({ exemptions: [{ files: ['src/x/**'], groups: ['RAW_TABLES'], why: ' ' }] })).toThrow(/needs its reason/)
    expect(() => guardrails({ exemptions: [{ files: ['src/x/**'], groups: ['RAW_TABLE'], why: 'x' }] })).toThrow(/unknown group/)
  })
})

describe('the core rules come from an unstable entry of ESLint', () => {
  it('an ESLint without one of them fails loudly; the real one passes', async () => {
    const { builtinRules } = await import('eslint/use-at-your-own-risk')
    expect(() => checkCoreRules(builtinRules)).not.toThrow()
    const without = new Map([...builtinRules].filter(([name]) => name !== 'max-lines'))
    expect(() => checkCoreRules(without)).toThrow(/no longer has max-lines/)
    expect(() => checkCoreRules(undefined)).toThrow(/no-restricted-syntax, no-restricted-imports, max-lines/)
  })
})

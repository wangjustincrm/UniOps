// @vitest-environment node
/**
 * The shared-rule guard (scripts/rules-guard.mjs, ISS-0338) as a test, so
 * `npm test` in the shell fails when any module breaks a shared rule:
 * a browser pop-up, an untyped button in a form, a hand-made detail header,
 * or a service numbering documents on its own.
 */
import { fileURLToPath } from 'node:url'
import { resolve, dirname } from 'node:path'

const here = dirname(fileURLToPath(import.meta.url))
const guardPath = resolve(here, '../../../scripts/rules-guard.mjs')

type Hit = { rule: string; file: string; line: number; text: string }
const load = () => import(/* @vite-ignore */ guardPath)

describe('rules-guard', () => {
  it('no module breaks a shared rule', async () => {
    const guard = await load()
    const lines = (guard.check() as Hit[]).map((h) => `${h.rule}  ${h.file}:${h.line}  ${h.text}`)
    expect(lines, 'See the rules at the top of scripts/rules-guard.mjs').toEqual([])
  })

  it('UI-DLG-001: browser confirm / alert / prompt; not the Shell dialog, not prose', async () => {
    const guard = await load()
    const rules = (src: string) => (guard.frontendHits(src, 'x/Page.tsx') as Hit[]).map((h) => h.rule)
    expect(rules("if (!confirm('Delete?')) return")).toEqual(['UI-DLG-001'])
    expect(rules('window.alert(msg)')).toEqual(['UI-DLG-001'])
    expect(rules('const r = prompt("Reason")')).toEqual(['UI-DLG-001'])
    expect(rules('dlg.confirm({ title: "x" })')).toEqual([])
    expect(rules('const ok = await notice.alert(x)')).toEqual([])
    expect(rules("desc: 'an email + Teams alert (for those who chose Teams)'")).toEqual([])
    expect(rules('onConfirm={() => remove()}')).toEqual([])
  })

  it('UI-BTN-002: a button inside a form without a type; typed or outside a form is fine', async () => {
    const guard = await load()
    const rules = (src: string) => (guard.frontendHits(src, 'x/Page.tsx') as Hit[]).map((h) => h.rule)
    expect(rules('<form onSubmit={s}><Link to="/pr"><Button variant="secondary">Cancel</Button></Link></form>')).toEqual(['UI-BTN-002'])
    expect(rules('<form>\n<button className="x" onClick={() => go()}>Add</button>\n</form>')).toEqual(['UI-BTN-002'])
    expect(rules('<form><Button type="button" onClick={() => a()}>Add</Button><Button type="submit">Save</Button></form>')).toEqual([])
    expect(rules('<Button onClick={() => a()}>Outside</Button><form><Input /></form>')).toEqual([])
    // the ">" of "=>" does not end the tag early, so a later type= still counts
    expect(rules('<form><Button onClick={() => a(b > c)} type="button">x</Button></form>')).toEqual([])
  })

  it('UI-HDR-001: an own <h1> on a detail page only', async () => {
    const guard = await load()
    const rules = (src: string, file: string) => (guard.frontendHits(src, file) as Hit[]).map((h) => h.rule)
    expect(rules('<h1 className="text-xl">PR</h1>', 'pages/pr/PrDetailPage.tsx')).toEqual(['UI-HDR-001'])
    expect(rules('<h1>Staff</h1>', 'pages/staff/StaffDetail.tsx')).toEqual(['UI-HDR-001'])
    expect(rules('<DetailHeader title="PR" />', 'pages/pr/PrDetailPage.tsx')).toEqual([])
    expect(rules('<h1>PRs</h1>', 'pages/pr/PrListPage.tsx')).toEqual([])
  })

  it('NUM-001: a next-number function must call uniops_numbering.next_number', async () => {
    const guard = await load()
    const rules = (src: string, file = 'svc-api/app/crud/doc.py') => (guard.backendHits(src, file) as Hit[]).map((h) => h.rule)
    const own = [
      'async def _next_number(db: AsyncSession) -> str:',
      '    n = (await db.execute(select(func.count()).select_from(Doc))).scalar()',
      '    return f"DOC-{n + 1:04d}"',
      '',
      'async def other():',
      '    return next_number(db)  # not inside the def above',
    ].join('\n')
    expect(rules(own)).toEqual(['NUM-001'])
    const shared = [
      'async def _next_number(',
      '    db: AsyncSession,',
      ') -> str:',
      '    return await next_number(db, Doc.number, "DOC-", 4,',
      '                             counter=DocCounter)',
    ].join('\n')
    expect(rules(shared)).toEqual([])
    expect(rules('def next_jv_number(db):\n    return await next_number(db, JV.no, p)\n')).toEqual([])
    expect(rules('async def _next_run_no(db):\n    return stamp()\n')).toEqual(['NUM-001'])
    expect(rules('VALUE = 1\n', 'svc-api/app/crud/_numbering.py')).toEqual(['NUM-001'])
    expect(rules('def number_of_lines(x):\n    return len(x)\n')).toEqual([])
  })
})

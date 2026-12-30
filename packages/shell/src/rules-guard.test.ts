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

  it('UI-TBL-003: a table header takes its look from the Shell (08/12)', async () => {
    const guard = await load()
    const texts = (src: string) => (guard.frontendHits(src, 'x/Page.tsx') as Hit[])
      .filter((h) => h.rule === 'UI-TBL-003').map((h) => h.text)
    expect(texts('<THead><Tr className="bg-surface-subtle"><Th>A</Th></Tr></THead>'))
      .toEqual(['header row with its own classes: bg-surface-subtle'])
    expect(texts('<THead className="sticky top-0 z-10"><Tr><Th>A</Th></Tr></THead>'))
      .toEqual(['<THead> repeats Shell classes: sticky top-0 z-10'])
    expect(texts('<THead className={thCls}><Tr><Th>A</Th></Tr></THead>'))
      .toEqual(['<THead> gets its classes from a variable'])
    // second header row too, and a Tr outside the head is the page's business
    expect(texts('<THead><Tr><Th>A</Th></Tr>\n<Tr className="text-xs"><Th>B</Th></Tr></THead>')).toHaveLength(1)
    expect(texts('<THead className="z-20"><Tr><Th>A</Th></Tr></THead><TBody><Tr className="bg-danger-soft"><Td>1</Td></Tr></TBody>')).toEqual([])
  })

  it('UI-HDR-001: an own <h1> on a detail page only', async () => {
    const guard = await load()
    const rules = (src: string, file: string) => (guard.frontendHits(src, file) as Hit[]).map((h) => h.rule)
    expect(rules('<h1 className="text-xl">PR</h1>', 'pages/pr/PrDetailPage.tsx')).toEqual(['UI-HDR-001'])
    expect(rules('<h1>Staff</h1>', 'pages/staff/StaffDetail.tsx')).toEqual(['UI-HDR-001'])
    expect(rules('<DetailHeader title="PR" />', 'pages/pr/PrDetailPage.tsx')).toEqual([])
    expect(rules('<PageTitle>PR</PageTitle>', 'pages/pr/PrDetailPage.tsx')).toEqual(['UI-HDR-001'])
    expect(rules('<PageTitle>PRs</PageTitle>', 'pages/pr/PrListPage.tsx')).toEqual([])
  })

  it('UI-BTN-005: an icon-only button is an IconButton (ISS-0441)', async () => {
    const guard = await load()
    const n = (src: string) => (guard.iconOnlyHits(src) as unknown[]).length
    expect(n('<Button size="xs" onClick={() => go()}><X className="h-4 w-4" /></Button>')).toBe(1)
    expect(n('<Button aria-label="x">{open ? <Eye className="a" /> : <EyeOff />}</Button>')).toBe(1)
    expect(n('<Button icon={<X />} aria-label="Close" />')).toBe(1)
    expect(n('<Button size="icon-xs">{x}</Button>')).toBe(1)
    expect(n('<Button size="xs"><X /> Close</Button>')).toBe(0)
    expect(n('<Button icon={<X />}>Close</Button>')).toBe(0)
    expect(n('<IconButton label="Close" icon={<X />} />')).toBe(0)
  })

  it('UI-TXT-001: British spelling in text users read; keys and code are left (ISS-0455 B5)', async () => {
    const guard = await load()
    const n = (src: string) => (guard.spellingHits(src) as unknown[]).length
    expect(n('<p>Before it can be finalised</p>')).toBe(1)
    expect(n("const l = 'Brand Colour'")).toBe(1)
    expect(n('<Th>Cost Centre</Th>')).toBe(1)
    expect(n("label: 'Authorised PO total'")).toBe(1)
    expect(n('<p>Before it can be finalized</p>')).toBe(0)
    expect(n("const tab = 'centre'")).toBe(0)
    expect(n('row.cost_centre_code')).toBe(0)
    expect(n("'Pending Acknowledgement'")).toBe(0)
  })

  it('UI-BTN-006: a disabled button gives its reason with disabledReason, not a conditional title (ISS-0452 E)', async () => {
    const guard = await load()
    const n = (src: string) => (guard.disabledTitleHits(src) as unknown[]).length
    expect(n("<Button disabled={!bank} title={!bank ? 'Select a bank first' : undefined}>Run</Button>")).toBe(1)
    expect(n("<DocAction action=\"submit\" disabled={x}\n  title={x ? 'Attach a receipt' : undefined} />")).toBe(1)
    expect(n("<Button disabled={!bank} disabledReason={!bank ? 'Select a bank first' : undefined}>Run</Button>")).toBe(0)
    expect(n('<Button disabled={busy} title="Re-read this tab">Refresh</Button>')).toBe(0)
    expect(n("<Button title={open ? 'Close' : 'Open'}>x</Button>")).toBe(0)
  })

  it('UI-ROW-001: actions cells use RowAction or IconButton (ISS-0441)', async () => {
    const guard = await load()
    const n = (src: string) => (guard.rowActionHits(src) as unknown[]).length
    expect(n('<Td pin="end"><Button size="xs">Edit</Button></Td>')).toBe(1)
    expect(n('<Td align="right" pin="end" className={cn(a && "b")}><Link to="/x">View</Link></Td>')).toBe(1)
    expect(n('<Td pin="end"><RowAction as={Link} action="view" to="/x">View</RowAction></Td><Td><Button>x</Button></Td>')).toBe(0)
    expect(n('<Td pin="end" /><Td><Link to="/x">PR-1</Link></Td>')).toBe(0)
  })

  it('UI-TTL-001: a page title is the Shell PageTitle, without its own size (ISS-0443)', async () => {
    const guard = await load()
    const rules = (src: string) => (guard.frontendHits(src, 'pages/pr/PrListPage.tsx') as Hit[]).map((h) => h.rule)
    expect(rules('<h1 className="text-xl">PRs</h1>')).toEqual(['UI-TTL-001'])
    expect(rules('<PageTitle className="mt-2 text-xl">PRs</PageTitle>')).toEqual(['UI-TTL-001'])
    expect(rules('<PageTitle className="mt-2">PRs</PageTitle>')).toEqual([])
  })

  it('UI-DATE-004: dates through the Shell date helpers, time fields are TimeInput (ISS-0448)', async () => {
    const guard = await load()
    const hits = (src: string) => (guard.dateHits(guard.strip(src)) as (Hit & { fn: string })[]).map((h) => h.fn)
    expect(hits("d.toLocaleDateString('en-CA', { weekday: 'long' })")).toEqual(['toLocaleDateString'])
    expect(hits("d.toLocaleTimeString()")).toEqual(['toLocaleTimeString'])
    expect(hits("new Intl.DateTimeFormat('en-CA', { hour: 'numeric' })")).toEqual(['Intl.DateTimeFormat'])
    expect(hits("now.toLocaleString('en-CA', { month: 'long', year: 'numeric' })")).toEqual(['toLocaleString'])
    expect(hits("n.toLocaleString('en-US', { maximumFractionDigits: 2 })")).toEqual([])
    expect(hits("const t = new Date().toISOString().slice(0, 10)")).toEqual(['toISOString'])
    expect(hits("const at = new Date().toISOString()")).toEqual([])
    expect(hits('<Input type="time" value={v} />')).toEqual(['type=time'])
    expect(hits('<TimeInput value={v} onChange={setV} />')).toEqual([])
    expect(hits('export function timeAgo(iso: string) {}\nconst daysSince = (x) => 0')).toEqual(['timeAgo', 'daysSince'])
    // a comment that names the old way is fine
    expect(hits('// not `new Date().toISOString().slice(0, 10)`')).toEqual([])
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

  it('UI-TAB-001: a route title never contains a route parameter (ISS-0452)', async () => {
    const guard = await load()
    const n = (src: string) => (guard.routeTitleHits(src) as Hit[]).length
    expect(n("{ path: '/pr/:id', tab: { title: (p) => `PR ${short(p.id)}`, icon: 'X' } },")).toBe(1)
    expect(n("{ path: '/:visitId', tab: { title: (p) => `Visit ${p.visitId}`, icon: 'X' } },")).toBe(1)
    expect(n("{ path: '/pr/:id', tab: { title: loadingTitle('PR'), icon: 'X' } },")).toBe(0)
    expect(n("{ path: '/chain/:material', tab: { title: (p) => `Chain ${p.material ?? ''}`, icon: 'X' } },")).toBe(0)
    expect(n("tab: { title: 'Dashboard', icon: 'X' }")).toBe(0)
  })

  it('TASK-001: a task document_number is never made from an id (ISS-0452)', async () => {
    const guard = await load()
    const rules = (src: string) => (guard.backendHits(src, 'svc-api/app/services/tasks.py') as Hit[]).map((h) => h.rule)
    expect(rules('        document_number=str(visit.id)[:8],')).toEqual(['TASK-001'])
    expect(rules('        document_number=visit_reference(visit, visitor),')).toEqual([])
  })

  it('NUM-001: a number put together by hand, wherever it is (08/12)', async () => {
    const guard = await load()
    const hits = (src: string) => (guard.backendHits(src, 'svc-api/app/crud/doc.py') as (Hit & { fn?: string })[])
      .map((h) => `${h.rule} ${h.fn}`)
    expect(hits('    doc = Doc(pr_number=f"PR-{year}-{n:04d}", title=t)')).toEqual(['NUM-001 pr_number=PR-'])
    expect(hits('    row = {"jv_number": f"JV-{p}-{n:04d}"}')).toEqual(['NUM-001 jv_number=JV-'])
    expect(hits('    doc.claim_no = f"EXP{n:05d}"')).toEqual(['NUM-001 claim_no=EXP'])
    // the shared helper and plain labels are fine
    expect(hits('    pr_number = await next_number(db, PR.pr_number, f"PR-{yy}-", 4)')).toEqual([])
    expect(hits('    title = f"PR-{n}"')).toEqual([])
    expect(hits('    period = f"{y}-{m:02d}"')).toEqual([])
  })

  it('UI-BTN-002 one level down: a component in a form that draws an untyped button (08/12)', async () => {
    const guard = await load()
    const components = guard.componentButtons([
      ['x/Footer.tsx', 'export function FormFooter() {\n  return <div><Button variant="secondary">Cancel</Button></div>\n}'],
      ['x/Ok.tsx', 'export function OkFooter() {\n  return <Button type="button">Cancel</Button>\n}'],
      ['x/Icon.tsx', 'export const IconBtn = forwardRef((props, ref) => <Button ref={ref} {...props} />)'],
      ['x/Own.tsx', 'export function OwnForm() {\n  return <form><Button type="submit">Save</Button></form>\n}'],
    ])
    const rules = (src: string) => (guard.frontendHits(src, 'x/Page.tsx', components) as Hit[]).map((h) => h.text)
    const footer = rules('<form><FormFooter /></form>')
    expect(footer).toHaveLength(1)
    expect(footer[0]).toMatch(/^<FormFooter> draws a button without a type \(.*x\/Footer\.tsx:2\)$/)
    expect(rules('<form><IconBtn label="Show" onClick={t} /></form>')).toEqual(['<IconBtn> needs a type here (it hands its props to a button)'])
    expect(rules('<form><IconBtn type="button" label="Show" onClick={t} /><OkFooter /><OwnForm /></form>')).toEqual([])
    // outside a form nothing is asked
    expect(rules('<div><FormFooter /><IconBtn label="x" /></div>')).toEqual([])
  })

  it('UI-BTN-002 at any depth, through the file a component is imported from (09/12)', async () => {
    const guard = await load()
    const components = guard.componentButtons([
      // Outer draws no button itself, but Inner (two files away) does
      ['app/src/parts/Outer.tsx', "import { Middle } from './Middle'\nexport function Outer() {\n  return <div><Middle /></div>\n}"],
      ['app/src/parts/Middle.tsx', "import Inner from '@/parts/Inner'\nexport function Middle() {\n  return <section><Inner /></section>\n}"],
      ['app/src/parts/Inner.tsx', 'export default function Inner() {\n  return <Button variant="ghost">Remove</Button>\n}'],
      // two components called Footer: only the imported one counts
      ['app/src/a/Footer.tsx', 'export function Footer() {\n  return <Button>Cancel</Button>\n}'],
      ['app/src/b/Footer.tsx', 'export function Footer() {\n  return <Button type="button">Cancel</Button>\n}'],
    ])
    const texts = (src: string, file = 'app/src/pages/Page.tsx') =>
      (guard.frontendHits(src, file, components) as Hit[]).map((h) => h.text)
    const deep = texts("import { Outer } from '@/parts/Outer'\n<form><Outer /></form>")
    expect(deep).toHaveLength(1)
    expect(deep[0]).toMatch(/^<Outer> draws a button without a type \(through <Middle>, .*Inner\.tsx:2\)$/)
    expect(texts("import { Footer } from '../b/Footer'\n<form><Footer /></form>")).toEqual([])
    expect(texts("import { Footer } from '../a/Footer'\n<form><Footer /></form>")).toHaveLength(1)
    // a same-named component in another package is not guessed at
    expect(texts("import { Footer } from 'some-lib'\n<form><Footer /></form>")).toEqual([])
  })

  it('UI-DLG-002: Escape stays on unless the file is allowed (09/12)', async () => {
    const guard = await load()
    const texts = (src: string, allowed = 0) => (guard.escapeHits(src, allowed) as Hit[]).map((h) => h.rule)
    expect(texts('<Modal open onClose={c} title="x">')).toEqual([])
    expect(texts('<Modal open onClose={c} closeOnEscape={false} title="x">')).toEqual(['UI-DLG-002'])
    expect(texts('<Modal open onClose={c} closeOnEscape={false} title="x">', 1)).toEqual([])
    // one more than allowed fails, and so does one fewer (lower the allowance)
    expect(texts('<Modal closeOnEscape={false} /><Drawer closeOnEscape={false} />', 1)).toEqual(['UI-DLG-002'])
    expect(texts('<Modal open onClose={c} title="x">', 1)).toEqual(['UI-DLG-002'])
  })

  it('UI-DLG-003: a form window (Escape off) does not close on a backdrop click (ISS-0348)', async () => {
    const guard = await load()
    const texts = (src: string) => (guard.backdropHits(src) as Hit[]).map((h) => h.rule)
    expect(texts('<Modal open onClose={c} closeOnBackdrop closeOnEscape={false} title="x">')).toEqual(['UI-DLG-003'])
    expect(texts('<ShellModal open\n  closeOnBackdrop\n  closeOnEscape={false}\n  title={<>{a ? `B ${a.n}` : "B"}</>}\n>')).toEqual(['UI-DLG-003'])
    expect(texts('<Modal open onClose={c} closeOnBackdrop={true} closeOnEscape={false}>')).toEqual(['UI-DLG-003'])
    // a form without backdrop close, a view window with it, and an explicit false are fine
    expect(texts('<Modal open onClose={c} closeOnEscape={false} title="x">')).toEqual([])
    expect(texts('<Modal open onClose={c} closeOnBackdrop title="x">')).toEqual([])
    expect(texts('<Drawer open onClose={c} closeOnBackdrop={false} closeOnEscape={false}>')).toEqual([])
  })

  it('UI-BTN-003: a button does not draw its own spinner (ISS-0350)', async () => {
    const guard = await load()
    const n = (src: string) => (guard.spinnerHits(src) as Hit[]).length
    expect(n('<Button onClick={save} disabled={busy}>\n  {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Check />} Post\n</Button>')).toBe(1)
    expect(n('<Button size="sm">{saving && <Loader2 className="animate-spin" />}Save</Button>')).toBe(1)
    expect(n('<Button loading={busy} icon={<Check className="h-4 w-4" />}>Post</Button>')).toBe(0)
    // a spinner next to a button, not in it, is not this rule
    expect(n('<div>{busy && <Loader2 />}<Button onClick={go}>Go</Button></div>')).toBe(0)
  })

  it('UI-LDG-001: a module draws no spinner of its own (ISS-0350)', async () => {
    const guard = await load()
    const n = (src: string) => (guard.loaderHits(src) as Hit[]).length
    expect(n("import { Check, Loader2 } from 'lucide-react'")).toBe(1)
    expect(n("import {\n  Loader2 as Spin,\n  X,\n} from 'lucide-react'")).toBe(1)
    expect(n("import { RefreshCw } from 'lucide-react'\nimport { Spinner, LoadingState } from '@uniops/shell'")).toBe(0)
  })

  it('UI-PAG-001: lists page through the Shell Pagination (ISS-0350)', async () => {
    const guard = await load()
    const n = (src: string) => (guard.pagerHits(src) as Hit[]).length
    expect(n('export function ListPager({ page }: Props) {\n  return null\n}')).toBe(1)
    expect(n("<Pagination page={page} pageSize={50} total={total} onPageChange={setPage} />")).toBe(0)
    expect(n("export { Pagination } from '@uniops/shell'")).toBe(0)
  })

  it('UI-ERR-001: errors become text through the Shell errorText (ISS-0350)', async () => {
    const guard = await load()
    const n = (src: string) => (guard.errorHelperHits(src) as Hit[]).length
    expect(n('function errMsg(err: unknown, fallback: string): string {\n  return err instanceof ApiError ? err.message : fallback\n}')).toBe(1)
    expect(n('export const errorMessage = (e: unknown, fb = "x") => e instanceof Error && e.message ? e.message : fb')).toBe(1)
    expect(n("setError(errorText(err, 'Could not save', isApiError))")).toBe(0)
    // a catch block that shows the message is not a helper, nor is a check or a handler
    expect(n('export function isOverReceiptError(err: unknown): boolean {\n  return err instanceof Error && err.message.startsWith(P)\n}')).toBe(0)
    expect(n("const onActionError = (e: unknown) =>\n  setActionError(e instanceof Error ? e.message : 'Failed')")).toBe(0)
    expect(n("} catch (e) {\n  setMsg(e instanceof Error ? e.message : 'Failed')\n}")).toBe(0)
  })

  it('UI-ERR-002: a server detail becomes text through the Shell detailText (ISS-0420 B4)', async () => {
    const guard = await load()
    const n = (src: string) => (guard.detailHits(src) as Hit[]).length
    expect(n('throw new Error(err.detail ?? `HTTP ${res.status}`)')).toBe(1)
    expect(n("if (Array.isArray(detail)) {\n  return detail.map((d: any) => d.msg).join('; ')\n}")).toBe(1)
    expect(n("} else if (Array.isArray(err.detail) && err.detail.length > 0) {\n  detail = err.detail.map((e) => e.msg)\n}")).toBe(1)
    expect(n('throw new Error(detailText(err.detail, `HTTP ${res.status}`))')).toBe(0)
    // raw JSON of a detail on screen (ISS-0452)
    expect(n("detail = typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail)")).toBe(1)
    expect(n('body: JSON.stringify(body)')).toBe(0)
    // a list that is not a server detail is fine
    expect(n('if (Array.isArray(detail.locked)) setLocked(detail.locked)')).toBe(0)
  })

  it('UI-BTN-004: the Shell size sets the height of buttons and one-line fields (ISS-0350)', async () => {
    const guard = await load()
    const n = (src: string) => (guard.heightHits(src) as Hit[]).length
    expect(n('<Button size="sm" className="min-h-[44px]" onClick={go}>Go</Button>')).toBe(1)
    expect(n('<Select className="h-[44px]" value={v} onChange={c}>{opts}</Select>')).toBe(1)
    // the Tailwind step for 44px is the same height
    expect(n('<Button size="sm" className="h-11 min-w-11 rounded-none" onClick={go}>KG</Button>')).toBe(1)
    expect(n('<Button size="sm" className="h-110x" onClick={go}>Go</Button>')).toBe(0)
    expect(n('<Button size="sm" className="w-20" onClick={go}>Go</Button>')).toBe(0)
    // a text area may be sized
    expect(n('<Textarea className="min-h-[200px]" value={v} />')).toBe(0)
  })

  it('UI-MSG-001: a result stays on the page until closed (ISS-0350 point 10)', async () => {
    const guard = await load()
    const hits = (src: string) => guard.messageHits(src) as (Hit & { fn?: string })[]
    const n = (src: string) => hits(src).length
    // a pop-up of the module's own
    expect(n('export function ToastStack({ toasts }: P) {\n  return null\n}')).toBe(1)
    expect(n('export function useToasts() {\n  return {}\n}')).toBe(1)
    expect(n('function Toast({ ok, msg }: { ok: boolean; msg: string }) {\n  return null\n}')).toBe(1)
    // a result cleared by a timer, named by its setter
    expect(n('setBanner({ kind, text }); setTimeout(() => setBanner(null), 6000)')).toBe(1)
    expect(hits('setSaved(true); setTimeout(() => setSaved(false), 2500)')[0].fn).toBe('setSaved')
    // the Shell way, and a timer that is not a result, are fine
    expect(n('const msgs = useActionMessages()\nmsgs.success(\'Saved.\')')).toBe(0)
    expect(n('window.setTimeout(() => setHighlightId((h) => (h === id ? null : h)), 2600)')).toBe(0)
    expect(n('setTimeout(() => setOpen(false), 200)')).toBe(0)
  })

  it('UI-DLG-004: the closing row of buttons is the window footer (ISS-0350)', async () => {
    const guard = await load()
    const n = (src: string) => (guard.footerHits(src) as Hit[]).length
    const imp = "import { Modal, Drawer } from '@uniops/shell'\n"
    expect(n(imp + '<Modal open onClose={c} title="x">\n  <p>body</p>\n  <div className="mt-4 flex justify-end gap-2">\n    <Button type="button" onClick={c}>Cancel</Button>\n    <Button type="button" onClick={s}>Save</Button>\n  </div>\n  {confirmDlg.dialog}\n</Modal>')).toBe(1)
    expect(n(imp + '<Drawer open onClose={c} title="x">\n  <form onSubmit={s}>\n    <Input />\n    <div className="flex justify-end gap-2 pt-4">\n      <Button type="submit">Save</Button>\n    </div>\n  </form>\n</Drawer>')).toBe(1)
    // buttons in the footer, and a tool row in the middle of the body, are fine
    expect(n(imp + '<Modal open onClose={c} title="x" footer={<><Button type="button" onClick={c}>Cancel</Button></>}>\n  <div className="flex justify-end"><Button type="button" onClick={add}>Add row</Button></div>\n  <table />\n</Modal>')).toBe(0)
    // a warning box with its own action at the end of the body is not the button row
    expect(n(imp + '<Modal open onClose={c} title="x" footer={<b />}>\n  <div role="alert" className="flex justify-between"><span>Looks like a duplicate.</span><Button type="button" onClick={s}>Save anyway</Button></div>\n</Modal>')).toBe(0)
    // a window that is not the Shell one is not judged here
    expect(n("import { Modal } from './local'\n<Modal><div className=\"flex justify-end\"><Button>OK</Button></div></Modal>")).toBe(0)
  })

  it('UI-SHL-001: no module wrapper around the Shell window, no copy of a Shell name (ISS-0347, ISS-0350)', async () => {
    const guard = await load()
    const names = guard.shellExportNames() as Set<string>
    expect(names.has('Modal') && names.has('ROLE_LABELS') && names.has('Pagination')).toBe(true)
    const hits = (src: string) => (guard.shellCopyHits(src, names) as (Hit & { fn?: string })[]).map((h) => h.fn ?? 'wrapper')
    // the six local wrappers of ISS-0347 looked like this
    expect(hits("import { Modal as ShellModal } from '@uniops/shell'\n"
      + 'function Modal({ title, children, onClose }: P) {\n  return (\n    <ShellModal open onClose={onClose} title={title} closeOnEscape={false}>\n      {children}\n    </ShellModal>\n  )\n}\n'))
      .toEqual(['Modal', 'wrapper'])
    expect(hits("import { Modal } from '@uniops/shell'\n"
      + 'function ModalShell({ title, onClose, children }: P) {\n  return <Modal open onClose={onClose} title={title}>{children}</Modal>\n}\n'))
      .toEqual(['wrapper'])
    // a module copy of a Shell table or helper
    expect(hits("export const ROLE_LABELS: Record<UserRole, string> = { cfo: 'CFO' }\n")).toEqual(['ROLE_LABELS'])
    expect(hits('function Pagination({ page }: P) {\n  return <div />\n}\n')).toEqual(['Pagination'])
    // a window used directly, with its own content, is fine
    expect(hits("import { Modal } from '@uniops/shell'\n"
      + 'function AccountModal({ onClose }: P) {\n  return <Modal open onClose={onClose} title="x" footer={<b />}><p>body</p></Modal>\n}\n'))
      .toEqual([])
    // a wrapper around a Modal that is not the Shell one is not judged here
    expect(hits("import { Modal } from './local'\nfunction W({ children }: P) {\n  return <Modal>{children}</Modal>\n}\n")).toEqual([])
  })
})

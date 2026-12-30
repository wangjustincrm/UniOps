// @vitest-environment node
/**
 * The UI ratchet (scripts/ui-guard.mjs) as a test, so `npm test` in the shell
 * fails when a page adds hand-drawn controls, tables, overlays or raw colours.
 */
import { fileURLToPath } from 'node:url'
import { resolve, dirname } from 'node:path'

const here = dirname(fileURLToPath(import.meta.url))
const guardPath = resolve(here, '../../../scripts/ui-guard.mjs')

describe('ui-guard ratchet', () => {
  it('no page added hand-drawn UI since the baseline', async () => {
    const guard = await import(/* @vite-ignore */ guardPath)
    const bad = guard.regressions(guard.measure(), guard.loadBaseline())
    const lines = bad.map((b: { file: string; metric: string; allowed: number; now: number }) =>
      `${b.file}  ${b.metric}: ${b.allowed} -> ${b.now}`)
    expect(lines, 'Use @uniops/shell components / semantic tokens instead').toEqual([])
  })
  it('codes and ids on screen (ISS-0452)', async () => {
    const guard = await import(/* @vite-ignore */ guardPath)
    const n = (metric: string, src: string) => src.match(guard.METRICS[metric])?.length ?? 0
    expect(n('id-fragment', '{r.invoice_number ?? r.invoice_id.slice(0, 8)}')).toBe(1)
    expect(n('id-fragment', '`Visit #${v.id.slice(0, 8)}`')).toBe(1)
    expect(n('id-fragment', 'rows.slice(0, 8)')).toBe(0)
    expect(n('label-fallback', '{SYNC_LABEL[syncStatus] ?? syncStatus}')).toBe(1)
    expect(n('label-fallback', 'ROOM_TYPE_LABELS[r.room_type as RoomType] ?? r.room_type')).toBe(1)
    expect(n('label-fallback', "ACTION_WORDS[s] ?? s.replace(/_/g, ' ')")).toBe(0)
    expect(n('label-fallback', 'labelOf(SYNC_LABEL, syncStatus)')).toBe(0)
    expect(n('css-capitalize', '<dd className="capitalize text-fg-secondary">')).toBe(1)
    expect(n('raw-status', '<dd>{po.status}</dd>')).toBe(1)
    expect(n('raw-status', '<dd>{statusLabel(po.status)}</dd>')).toBe(0)
    expect(n('local-status-table', 'const PO_STATUS_LABELS: Record<string, string> = {')).toBe(1)
  })
  it('detects a raw button and a raw colour (positive control)', async () => {
    const guard = await import(/* @vite-ignore */ guardPath)
    const src = '<button className="bg-red-500 text-neutral-400">x</button>'
    expect(src.match(guard.METRICS['raw-control'])?.length).toBe(1)
    expect(src.match(guard.METRICS['raw-color'])?.length).toBe(2)
  })
  it('flags control chrome on a Shell Select (it lands on the wrapper)', async () => {
    const guard = await import(/* @vite-ignore */ guardPath)
    const re = guard.METRICS['select-chrome']
    expect('<Select className={inputCls} value={v}>'.match(re)?.length).toBe(1)
    expect('<Select className={fldCls(errors.x)}>'.match(re)?.length).toBe(1)
    expect('<Select className={`${INPUT} w-full`} value={v}>'.match(re)?.length).toBe(1)
    expect('<Select value={v}\n  className="h-10 rounded-lg border px-3">'.match(re)?.length).toBe(1)
    expect('<Select className="w-full" error={!!e} onChange={(e) => f(e)}>'.match(re)).toBeNull()
    expect('<Select className="w-40"><option /></Select><div className="border">'.match(re)).toBeNull()
  })
  it('input-chrome: frame classes or a style constant on a Shell Input/Textarea; not layout, not bare', async () => {
    const guard = await import(/* @vite-ignore */ guardPath)
    const re = guard.METRICS['input-chrome']
    expect('<Input className={inputCls} value={v} />'.match(re)?.length).toBe(1)
    expect('<Input className={fldCls(errors.x)} />'.match(re)?.length).toBe(1)
    expect('<Textarea className={cn(INPUT_SM_CLS, "w-36")} />'.match(re)?.length).toBe(1)
    expect('<Input value={v}\n  className="h-8 rounded border px-2" />'.match(re)?.length).toBe(1)
    expect('<SearchInput className="bg-surface-sunken" />'.match(re)?.length).toBe(1)
    expect('<Input className={cn("w-40", err ? "border-danger-solid" : "")} />'.match(re)?.length).toBe(1)
    // allowed: layout / typography, state props, bare composite cells, MFA code box
    expect('<Input error={!!e} warning inputSize="sm" className="w-20 text-right font-mono" />'.match(re)).toBeNull()
    expect('<Input bare className="text-right px-2 py-1.5 focus:ring-1" />'.match(re)).toBeNull()
    // bare after an arrow-function prop: the ">" of "=>" must not end the attribute scan
    expect('<Input onChange={(e) => f(e)} bare className="rounded-lg" />'.match(re)).toBeNull()
    expect('<Input className="h-12 px-0 text-center font-mono text-lg" />'.match(re)).toBeNull()
    expect('<Input className={cn("pr-12", inputClassName)} />'.match(re)).toBeNull()
    expect('<Input className="w-40" /><div className="rounded border">'.match(re)).toBeNull()
  })
  it('hand-badge: a tinted span with badge padding, pill or square; not a chip, not layout', async () => {
    const guard = await import(/* @vite-ignore */ guardPath)
    const re = guard.METRICS['hand-badge']
    const hit = (src: string) => src.match(re)?.length ?? 0
    expect(hit('<span className="rounded-full bg-success-soft px-2 py-0.5 text-xs text-success-fg">Active</span>')).toBe(1)
    expect(hit('<span className="rounded bg-surface-strong px-1 py-0.5 text-2xs text-fg-muted">ignored</span>')).toBe(1)
    expect(hit("<span title={x} className={cn('rounded border px-1.5 py-0.5 text-2xs', st.cls)}>")).toBe(1)
    expect(hit("<span className={cn('rounded-full px-2 py-0.5', STATUS_STYLE[s])}>")).toBe(1)
    expect(hit('<div className="rounded-md bg-primary-50 px-2 py-0.5">x</div>')).toBe(1)
    // not badges
    expect(hit('<span data-chip key={u.id} className="rounded-full bg-primary-50 px-2 py-0.5">Ann <Button /></span>')).toBe(0)
    expect(hit('<div className="rounded-lg border bg-surface px-4 py-3">card</div>')).toBe(0)
    expect(hit('<span className="rounded px-1 py-0.5 font-mono text-xs">code</span>')).toBe(0)
    expect(hit('<Badge variant="success" size="sm">Active</Badge>')).toBe(0)
    // data-chip after an arrow-function prop still exempts
    expect(hit('<span onClick={() => f()} data-chip className="rounded-full bg-primary-50 px-2 py-0.5">x</span>')).toBe(0)
  })
  it('badge-chrome-string: badge chrome kept in a string constant', async () => {
    const guard = await import(/* @vite-ignore */ guardPath)
    const re = guard.METRICS['badge-chrome-string']
    const hit = (src: string) => src.match(re)?.length ?? 0
    expect(hit("const cls = 'shrink-0 inline-flex rounded-full px-1.5 py-0.5 text-2xs font-medium'")).toBe(1)
    expect(hit('const PILL = "rounded px-2 py-0.5 text-xs"')).toBe(1)
    expect(hit("const card = 'rounded-lg border bg-surface p-3'")).toBe(0)
    expect(hit("const row = 'rounded-md px-3 py-2 text-sm'")).toBe(0)
    expect(hit("const tone = 'success'")).toBe(0)
  })
  it('hand-card / card-chrome-string: a hand-drawn panel frame; not menus, state frames or Card', async () => {
    const guard = await import(/* @vite-ignore */ guardPath)
    const card = (src: string) => src.match(guard.METRICS['hand-card'])?.length ?? 0
    const str = (src: string) => src.match(guard.METRICS['card-chrome-string'])?.length ?? 0
    expect(card('<div className="rounded-xl border border-line bg-surface p-5">x</div>')).toBe(1)
    expect(card('<section className={cn("rounded-lg border bg-surface", open && "p-4")}>')).toBe(1)
    expect(card('<div className="absolute rounded-lg border bg-surface shadow-lg">menu</div>')).toBe(0)
    expect(card('<div className="rounded-lg border border-warning-line bg-surface p-3">!</div>')).toBe(0)
    expect(card('<div className="rounded-lg border bg-surface-subtle p-3">tinted</div>')).toBe(0)
    expect(card('<div data-panel className="rounded-xl border bg-surface">x</div>')).toBe(0)
    expect(card('<Card inset className="p-4">x</Card>')).toBe(0)
    expect(str("const panel = 'rounded-xl border border-line bg-surface p-6'")).toBe(1)
    expect(str("const menu = 'rounded-lg border bg-surface shadow-lg'")).toBe(0)
  })
  it('pill-no-py: a tinted px-only pill; not count bubbles or padded boxes', async () => {
    const guard = await import(/* @vite-ignore */ guardPath)
    const hit = (src: string) => src.match(guard.METRICS['pill-no-py'])?.length ?? 0
    expect(hit('<span className="mr-1 rounded bg-primary-50 px-1 font-medium text-primary-700">Manager</span>')).toBe(1)
    expect(hit('<span className="rounded-full bg-danger-soft px-1.5 text-2xs text-danger-fg">NC only</span>')).toBe(1)
    expect(hit('<span className="inline-flex h-5 min-w-5 rounded-full bg-warning-solid px-1 text-2xs">3</span>')).toBe(0)
    expect(hit('<p className="rounded bg-warning-soft px-2 py-1 text-2xs">note</p>')).toBe(0)
    expect(hit('<Badge variant="danger" size="sm">NC only</Badge>')).toBe(0)
  })
  it('hand-accent-fill: bg-primary-600/700 with text-white in one class string, either order; not tints or tokens', async () => {
    const guard = await import(/* @vite-ignore */ guardPath)
    const hit = (src: string) => src.match(guard.METRICS['hand-accent-fill'])?.length ?? 0
    expect(hit('<Link className="rounded-lg bg-primary-600 px-4 py-2 text-white hover:bg-primary-700">New</Link>')).toBe(1)
    expect(hit("<span className={cn('x', on && 'text-white ring-4 bg-primary-700')}>1</span>")).toBe(1)
    expect(hit('className="gap-1.5 bg-primary-600 hover:bg-primary-700 text-white"')).toBe(1)
    expect(hit('className={`rounded ${x} bg-primary-700 text-white`}')).toBe(1)
    // not hand fills
    expect(hit('<span className="rounded-full bg-primary-700/10 text-primary-700">x</span>')).toBe(0)
    expect(hit('<div className="bg-primary-700/70 text-white">x</div>')).toBe(0)
    expect(hit('<div className="rounded-xl bg-primary-700 px-3">x</div><p className="text-white">y</p>')).toBe(0)
    expect(hit('<Link className="bg-accent-fill text-fg-on-accent-fill hover:bg-accent-fill-hover">New</Link>')).toBe(0)
    expect(hit('<span className="bg-primary-600 text-white-ish">x</span>')).toBe(0)
  })
  it('thead-row-bg: a page colour on the header row; not a bare row, not body rows', async () => {
    const guard = await import(/* @vite-ignore */ guardPath)
    const hit = (src: string) => src.match(guard.METRICS['thead-row-bg'])?.length ?? 0
    expect(hit('<THead>\n  <Tr className="bg-surface-subtle">')).toBe(1)
    expect(hit('<THead stickyTop="top-12"><Tr className={cn("text-xs", "bg-surface-subtle/95")}>')).toBe(1)
    // not a header-row background
    expect(hit('<THead>\n  <Tr className="text-left text-xs text-fg-muted">')).toBe(0)
    expect(hit('<THead><Tr>')).toBe(0)
    expect(hit('<TBody><Tr className="bg-accent-soft">')).toBe(0)
    expect(hit('<THead><Tr><Th className="bg-surface">x</Th>')).toBe(0)
  })
  it('a "/*" inside a string is not a comment (accept="image/*")', async () => {
    const guard = await import(/* @vite-ignore */ guardPath)
    const src = '<FileInput accept="image/*" />\n<button>x</button>\n/* gone */<input />'
    const stripped = guard.code(src)
    expect(stripped.match(guard.METRICS['raw-control'])?.length).toBe(2)
    expect(stripped).not.toContain('gone')
  })
  it('ISS-0447: table and field width checks', async () => {
    const guard = await import(/* @vite-ignore */ guardPath)
    const n = (m: string, src: string) => src.match(guard.METRICS[m])?.length ?? 0
    expect(n('table-no-fit', '<Table density="compact" fit={false} className="min-w-full">')).toBe(1)
    expect(n('table-no-fit', '<Table fit><Tr><Td fit={false} /></Tr>')).toBe(0)
    expect(n('table-width-class', '<Table density="compact" fit className="min-w-[80rem] table-fixed">')).toBe(1)
    expect(n('table-width-class', '<Table className="whitespace-nowrap">')).toBe(1)
    expect(n('table-width-class', '<Table className="min-w-max">')).toBe(1)
    expect(n('table-width-class', '<Table className="min-w-full"><Tr><Td className="whitespace-nowrap">')).toBe(0)
    expect(n('cell-truncate', '<Td className="max-w-md truncate">x</Td>')).toBe(1)
    expect(n('cell-truncate', '<Td>\n  <span className="block truncate">{name}</span>\n</Td>')).toBe(1)
    expect(n('cell-truncate', '<Td><ClampText>{name}</ClampText></Td><p className="truncate">x</p>')).toBe(0)
    expect(n('amount-clipped', '<span className="min-w-0 truncate" title={t}>\n  {formatAmount(v, "CAD")}\n</span>')).toBe(1)
    expect(n('amount-clipped', '<span className="whitespace-nowrap">{formatAmount(v, "CAD")}</span>')).toBe(0)
    expect(n('narrow-control', '<Input type="month" className="w-36" />')).toBe(1)
    expect(n('narrow-control', '<Select value={v} className="block w-28" onChange={(e) => f(e)}>')).toBe(1)
    expect(n('narrow-control', '<Input className="w-full sm:w-32 text-right" />')).toBe(1)
    expect(n('narrow-control', '<Select className="block w-24" narrow>')).toBe(0)
    expect(n('narrow-control', '<Input className="w-40" /><Input className="w-full min-w-20" />')).toBe(0)
  })
})

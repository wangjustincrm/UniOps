#!/usr/bin/env node
/**
 * Shared-rule guard (ISS-0338): rules every module follows, so a new module
 * does not repeat a bug that was already fixed in another one.
 *
 *   node scripts/rules-guard.mjs     check: exit 1 on any hit
 *
 * Unlike ui-guard (a ratchet that lets old counts stay), these are hard rules:
 * the code is clean today, so any hit fails. The rule names are the ones
 * proposed for EPMS.md §3.20 UI Conventions (UI-BTN-001 there is the busy
 * button rule, so the button-type rule is UI-BTN-002).
 *
 *   UI-DLG-001  No browser confirm() / alert() / prompt(). Ask and tell in the
 *               page: useConfirmDialog / ConfirmDialog / ActionMessage from
 *               @uniops/shell. (ISS-0339)
 *   UI-BTN-002  Every <Button> / <button> written inside a <form> states its
 *               type. Without one it is a submit button: a click (or Enter in
 *               a field) saves, submits or cancels by accident. (ISS-0325,
 *               ISS-0326, ISS-0331, ISS-0335, ISS-0336)
 *               Also one level down (08/12): a component used inside a form
 *               may not draw a button without a type itself, and a component
 *               that hands its props to a button (IconButton) needs a type
 *               where the form uses it.
 *   UI-TBL-003  A table header takes its look from the Shell (08/12): no
 *               className on a <Tr> inside <THead>, and a <THead> repeats none
 *               of what the Shell THead / Th set (sticky, top-0, z-10,
 *               background, text) and gets no class from a variable. (ISS-0337,
 *               ISS-0343)
 *   UI-HDR-001  A detail page (…Detail.tsx / …DetailPage.tsx) draws its header
 *               with DetailHeader / DocAction from @uniops/shell, not its own
 *               <h1>. (ISS-0340)
 *   NUM-001     A backend service issues document numbers only through
 *               uniops_numbering.next_number (packages/numbering): no own
 *               numbering module, every next-number function calls it, and
 *               no number is put together by hand (`pr_number = f"PR-…"`).
 *               (ISS-0328, ISS-0332, ISS-0333, ISS-0334)
 *
 * The ui-guard metric 'thead-row-bg' (baseline 0) checks part of UI-TBL-003
 * too; this guard checks all of it.
 *
 * Limits: the checks read source text. Components are matched by name and only
 * one level down; a number built in two steps (prefix in one variable, counter
 * in another) is not seen. The Shell form-keys guard still stops Enter.
 */
import { readFileSync, readdirSync, statSync, existsSync } from 'node:fs'
import { join, relative, resolve, dirname, basename } from 'node:path'
import { fileURLToPath } from 'node:url'
import { apps } from './ui-guard.mjs'

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..')

/** Known, reviewed exceptions: `file` or `file:function`, with the reason. */
export const EXCEPTIONS = {
  // MRP outlook / MPS run numbers are a timestamp (FCV-/MPS-YYYYMM-MMDDHH, -N
  // on a same-hour clash), the business owner's design, not a counter. Left
  // to the administrator (Portal admin file, ISS-0338).
  'mrp-api/app/services/numbering.py': 'MRP timestamp numbers (owner design)',
  'mrp-api/app/services/numbering.py:next_timestamped_no': 'MRP timestamp numbers (owner design)',
  'mrp-api/app/api/v1/mps.py:_next_run_no': 'MRP timestamp numbers (owner design)',
  // Numbers put together by hand that are not issued here (08/12):
  'finance-api/app/services/nc_sync.py:jv_number=JV-': 'NC import keeps the voucher number NC gave',
  'finance-api/app/crud/gl.py:source_doc_number=OPEN-': 'label of the opening entry (one per date), not a counter',
  'finance-api/app/crud/gl.py:source_doc_number=CLOSE-': 'label of the year-end close (one per year), not a counter',
  // Table headers (08/12):
  'finance/src/pages/finance/BudgetActualBreakdown.tsx:Tr=border-b-2 bg-white/95 text-sm font-semibold text-fg backdrop-blur':
    'the totals row, kept in the sticky header on purpose (white, bold)',
}

// One JSX opening tag: attribute text, with {…} values up to three levels deep
// (so the ">" of "=>" inside onClick={() => …} does not end the tag).
const TAG = String.raw`(?:[^<>{}]|\{(?:[^{}]|\{(?:[^{}]|\{[^{}]*\})*\})*\})*`

export const RULES = {
  // confirm( / alert( / prompt( / window.confirm( … — not dlg.confirm(, not
  // prose such as "a Teams alert (for …)".
  'UI-DLG-001': /(?<![\w.$])(?:window\.)?(?:confirm|alert|prompt)\(/g,
  'UI-BTN-002': new RegExp(String.raw`<(?:Button|button)\b${TAG}>`, 'g'),
  'UI-HDR-001': /<h1\b/g,
  // def _next_number / next_jv_number / _next_batch_number / _next_run_no …
  'NUM-001': /^([ \t]*)(?:async[ \t]+)?def[ \t]+(_?(?:next|new|gen|generate|make|alloc|allocate)_\w*?(?:number|_no))[ \t]*\(/gm,
}

/** A number field given an f-string that starts with a code: jv_number=f"JV-…",
 *  "po_number": f"PO-…". Group 1 = field, group 2 = the code. */
const HAND_NUMBER = /\b([a-z_]*(?:number|_no))["']?\s*[=:]\s*f["']([A-Z]{2,}[-_]?)/g

// Component definitions: function Name( / const Name = forwardRef(( …
const COMPONENT = /^(?:export[ \t]+)?(?:default[ \t]+)?(?:function[ \t]+([A-Z]\w*)[ \t]*[(<]|const[ \t]+([A-Z]\w*)[ \t]*(?::[^=\n]+)?=)/gm
const FORM = /<form\b[\s\S]*?<\/form>/g
const hasType = (tag) => /\btype\s*=/.test(tag)
/** Classes the Shell THead / Th already set: a page may not repeat them on a THead. */
const SHELL_HEAD = /^(?:sticky|top-0|z-10|bg-.*|text-.*|font-.*|border-.*|backdrop-.*|shadow.*)$/

/** UI-TBL-003 hits in one source: { line, text, fn } (fn = exception key part). */
export function headHits(src) {
  const out = []
  for (const head of src.matchAll(/<THead\b[\s\S]*?<\/THead>/g)) {
    const tag = head[0].match(new RegExp(String.raw`^<THead\b${TAG}>`))?.[0] ?? ''
    const line = lineOf(src, head.index)
    if (/className=\{/.test(tag)) out.push({ line, text: '<THead> gets its classes from a variable', fn: 'THead={}' })
    const cls = tag.match(/className="([^"]*)"/)?.[1].split(/\s+/).filter((c) => SHELL_HEAD.test(c)) ?? []
    if (cls.length) out.push({ line, text: `<THead> repeats Shell classes: ${cls.join(' ')}`, fn: `THead=${cls.join(' ')}` })
    const body = head[0].slice(tag.length)
    for (const tr of body.matchAll(new RegExp(String.raw`<Tr\b${TAG}>`, 'g'))) {
      const c = tr[0].match(/className=(?:"([^"]*)"|\{)/)
      if (!c) continue
      out.push({ line: lineOf(src, head.index + tag.length + tr.index), text: `header row with its own classes: ${c[1] ?? '{…}'}`, fn: `Tr=${c[1] ?? '{}'}` })
    }
  }
  return out
}

/** What each component (by name) draws: `fixed` = a button without a type of
 *  its own (a submit button wherever it lands), `passes` = it hands its props
 *  to a button (IconButton): then the caller must give the type. Buttons inside
 *  the component's own <form> are checked there already. */
export function componentButtons(sources) {
  const map = new Map()
  for (const [file, src] of sources) {
    const defs = [...src.matchAll(COMPONENT)].map((m) => ({ name: m[1] || m[2], i: m.index }))
    defs.forEach((d, k) => {
      const body = src.slice(d.i, k + 1 < defs.length ? defs[k + 1].i : src.length).replace(FORM, blank)
      for (const b of body.matchAll(RULES['UI-BTN-002'])) {
        if (hasType(b[0])) continue
        const entry = map.get(d.name) ?? { fixed: [], passes: false }
        if (/\{\s*\.\.\.\w+\s*\}/.test(b[0])) entry.passes = true
        else entry.fixed.push(`${rel(file)}:${lineOf(src, d.i + b.index)}`)
        map.set(d.name, entry)
      }
    })
  }
  return map
}

function walk(dir, test, out = []) {
  if (!existsSync(dir)) return out
  for (const name of readdirSync(dir)) {
    if (name === 'node_modules' || name === '_retired' || name === 'dist' || name.startsWith('.')) continue
    const p = join(dir, name)
    if (statSync(p).isDirectory()) walk(p, test, out)
    else if (test(name)) out.push(p)
  }
  return out
}

/** ui-guard's comment stripping, but a removed comment keeps its line breaks,
 *  so a hit reports the line it is really on. */
const blank = (s) => s.replace(/[^\n]/g, '')
export function strip(src) {
  return src
    .replace(/(^|[\s{(,;=])\/\*[\s\S]*?\*\//g, (m, p) => p + blank(m.slice(p.length)))
    .replace(/(^|[^:"'`\\])\/\/[^\n]*/g, '$1')
    .replace(/\{\s*\/\*[\s\S]*?\*\/\s*\}/g, blank)
}

const rel = (p) => relative(ROOT, p).split('\\').join('/')
const lineOf = (src, i) => src.slice(0, i).split('\n').length
const isTest = (name) => /\.(test|spec|stories)\.[jt]sx?$/.test(name)

/** Hits in one front-end source text (comments already stripped). */
export function frontendHits(src, file, components = new Map()) {
  const out = []
  const name = basename(file)
  for (const m of src.matchAll(RULES['UI-DLG-001'])) {
    out.push({ rule: 'UI-DLG-001', line: lineOf(src, m.index), text: m[0] })
  }
  if (!name.endsWith('.tsx')) return out
  for (const form of src.matchAll(FORM)) {
    for (const b of form[0].matchAll(RULES['UI-BTN-002'])) {
      if (!hasType(b[0])) {
        out.push({ rule: 'UI-BTN-002', line: lineOf(src, form.index + b.index), text: b[0].replace(/\s+/g, ' ').slice(0, 80) })
      }
    }
    for (const t of form[0].matchAll(new RegExp(String.raw`<([A-Z]\w*)\b${TAG}>`, 'g'))) {
      const c = components.get(t[1])
      if (!c || t[1] === 'Button') continue
      const line = lineOf(src, form.index + t.index)
      if (c.fixed.length) out.push({ rule: 'UI-BTN-002', line, text: `<${t[1]}> draws a button without a type (${c.fixed[0]})` })
      else if (c.passes && !hasType(t[0])) out.push({ rule: 'UI-BTN-002', line, text: `<${t[1]}> needs a type here (it hands its props to a button)` })
    }
  }
  for (const h of headHits(src)) out.push({ rule: 'UI-TBL-003', ...h })
  if (/Detail(?:Page)?\.tsx$/.test(name)) {
    for (const m of src.matchAll(RULES['UI-HDR-001'])) {
      out.push({ rule: 'UI-HDR-001', line: lineOf(src, m.index), text: '<h1>' })
    }
  }
  return out
}

/** Hits in one backend Python file. */
export function backendHits(src, file) {
  const out = []
  if (/numbering/i.test(basename(file))) {
    out.push({ rule: 'NUM-001', line: 1, text: 'own numbering module' })
  }
  const lines = src.split('\n')
  for (const m of src.matchAll(RULES['NUM-001'])) {
    const indent = m[1].length
    const start = lineOf(src, m.index)
    // the function body: following lines indented deeper than the def
    let body = ''
    for (let i = start; i < lines.length; i++) {
      const l = lines[i]
      if (l.trim() && l.length - l.trimStart().length <= indent && !/^\s*[)\]]/.test(l)) break
      body += l + '\n'
    }
    if (!/\bnext_number\s*\(/.test(body)) {
      out.push({ rule: 'NUM-001', line: start, text: `def ${m[2]} does not call uniops_numbering.next_number`, fn: m[2] })
    }
  }
  for (const m of src.matchAll(HAND_NUMBER)) {
    const fn = `${m[1]}=${m[2]}`
    out.push({ rule: 'NUM-001', line: lineOf(src, m.index), text: `${m[1]} put together by hand (f"${m[2]}…"): use uniops_numbering.next_number`, fn })
  }
  return out
}

export function check() {
  const hits = []
  const front = [...apps().map((a) => join(ROOT, a, 'src')), join(ROOT, 'packages/shell/src')]
  const sources = new Map()
  for (const dir of front) {
    for (const f of walk(dir, (n) => /\.tsx?$/.test(n) && !n.endsWith('.d.ts') && !isTest(n))) {
      sources.set(f, strip(readFileSync(f, 'utf8')))
    }
  }
  const components = componentButtons([...sources].filter(([f]) => f.endsWith('.tsx')))
  const used = new Set()
  for (const [f, src] of sources) {
    for (const h of frontendHits(src, f, components)) {
      const key = h.fn ? `${rel(f)}:${h.fn}` : null
      if (key && EXCEPTIONS[key]) { used.add(key); continue }
      hits.push({ file: rel(f), ...h })
    }
  }
  const services = readdirSync(ROOT).filter((d) => d.endsWith('-api') && existsSync(join(ROOT, d, 'app')))
  for (const svc of services) {
    for (const f of walk(join(ROOT, svc, 'app'), (n) => n.endsWith('.py'))) {
      for (const h of backendHits(readFileSync(f, 'utf8'), f)) {
        const file = rel(f)
        const key = h.fn ? `${file}:${h.fn}` : file
        if (EXCEPTIONS[key]) { used.add(key); continue }
        hits.push({ file, ...h })
      }
    }
  }
  // An exception that no longer matches anything must be removed from the list.
  for (const key of Object.keys(EXCEPTIONS)) {
    if (!used.has(key)) hits.push({ rule: 'EXCEPTION', file: key.split(':')[0], line: 0, text: `exception "${key}" no longer needed: remove it from EXCEPTIONS` })
  }
  return hits
}

function main() {
  const hits = check()
  if (!hits.length) {
    console.log('rules-guard: OK (UI-DLG-001, UI-BTN-002, UI-TBL-003, UI-HDR-001, NUM-001)')
    return 0
  }
  console.error('rules-guard: shared rules broken (see the header of scripts/rules-guard.mjs):\n')
  for (const h of hits) console.error(`  ${h.rule}  ${h.file}:${h.line}  ${h.text}`)
  return 1
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  process.exit(main())
}

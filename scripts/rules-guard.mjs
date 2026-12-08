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
 *   UI-HDR-001  A detail page (…Detail.tsx / …DetailPage.tsx) draws its header
 *               with DetailHeader / DocAction from @uniops/shell, not its own
 *               <h1>. (ISS-0340)
 *   NUM-001     A backend service issues document numbers only through
 *               uniops_numbering.next_number (packages/numbering): no own
 *               numbering module, and every next-number function calls it.
 *               (ISS-0328, ISS-0332, ISS-0333, ISS-0334)
 *
 * The table header row rule (UI-TBL-003: no page-made background on a <THead>
 * row, ISS-0337) is the ui-guard metric 'thead-row-bg', a ratchet, because 43
 * files still had one when it was added.
 *
 * Limits: the checks read source text. A button rendered by a child component
 * inside a form is not seen (the Shell form-keys guard still stops Enter); a
 * numbering function with another name is not seen.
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
export function frontendHits(src, file) {
  const out = []
  const name = basename(file)
  for (const m of src.matchAll(RULES['UI-DLG-001'])) {
    out.push({ rule: 'UI-DLG-001', line: lineOf(src, m.index), text: m[0] })
  }
  if (!name.endsWith('.tsx')) return out
  for (const form of src.matchAll(/<form\b[\s\S]*?<\/form>/g)) {
    for (const b of form[0].matchAll(RULES['UI-BTN-002'])) {
      if (!/\btype\s*=/.test(b[0])) {
        out.push({ rule: 'UI-BTN-002', line: lineOf(src, form.index + b.index), text: b[0].replace(/\s+/g, ' ').slice(0, 80) })
      }
    }
  }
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
  return out
}

export function check() {
  const hits = []
  const front = [...apps().map((a) => join(ROOT, a, 'src')), join(ROOT, 'packages/shell/src')]
  for (const dir of front) {
    for (const f of walk(dir, (n) => /\.tsx?$/.test(n) && !n.endsWith('.d.ts') && !isTest(n))) {
      for (const h of frontendHits(strip(readFileSync(f, 'utf8')), f)) hits.push({ file: rel(f), ...h })
    }
  }
  const services = readdirSync(ROOT).filter((d) => d.endsWith('-api') && existsSync(join(ROOT, d, 'app')))
  const used = new Set()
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
    console.log('rules-guard: OK (UI-DLG-001, UI-BTN-002, UI-HDR-001, NUM-001)')
    return 0
  }
  console.error('rules-guard: shared rules broken (see the header of scripts/rules-guard.mjs):\n')
  for (const h of hits) console.error(`  ${h.rule}  ${h.file}:${h.line}  ${h.text}`)
  return 1
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  process.exit(main())
}

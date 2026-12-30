#!/usr/bin/env node
/**
 * UI ratchet guard — pages must draw with @uniops/shell, not by hand.
 *
 *   node scripts/ui-guard.mjs            check: exit 1 if any file got worse
 *   node scripts/ui-guard.mjs --update   lower the baseline to today's counts
 *                                         (never raises a count)
 *   node scripts/ui-guard.mjs --report   per-app totals, no check
 *   node scripts/ui-guard.mjs --adopt ehs/   admit today's counts for files under
 *                                         a path — ONLY when merging work that was
 *                                         written before the guard (a whole new
 *                                         module branch). Not for new code.
 *
 * For every .tsx under each app's src/ it counts the things that belong in the
 * Shell (raw controls, hand-made tables and overlays, non-token colours,
 * arbitrary sizes, shouting type, emoji). The baseline in
 * packages/shell/ui-guard-baseline.json records today's count per file and
 * metric. A file may only go DOWN. A new file starts at 0 for everything.
 *
 * Why a ratchet: the goal is "re-skin UniOps by editing packages/shell only".
 * Migrating ~2,700 call sites takes several releases; the ratchet makes sure
 * new feature work does not add new ones while that happens.
 */
import { readFileSync, writeFileSync, readdirSync, statSync, existsSync } from 'node:fs'
import { join, relative, resolve, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const BASELINE = join(ROOT, 'packages/shell/ui-guard-baseline.json')

export const METRICS = {
  // <button>, <input>, <select>, <textarea> written in a page
  'raw-control': /<(?:button|input|select|textarea)\b/g,
  // hand-built tables: use TableScroll/Table/THead/Th/Td
  'raw-table': /<(?:table|thead|tbody|tfoot|tr|th|td)\b/g,
  // home-made modal backdrops: use Modal / Drawer / ConfirmDialog
  'raw-overlay': /\bfixed inset-0\b/g,
  // colour outside the semantic tokens: raw Tailwind hues, raw neutral steps,
  // hex / rgb literals, arbitrary colour classes
  'raw-color': new RegExp(
    String.raw`(?<![\w-])(?:[\w\-\[\]&>=.:]+:)?(?:text|bg|border(?:-[trblxy])?|divide|ring|outline|fill|stroke|from|via|to|decoration|placeholder|shadow|accent|caret)-` +
    String.raw`(?:(?:red|rose|amber|yellow|orange|green|emerald|lime|blue|sky|teal|cyan|purple|violet|indigo|fuchsia|pink|gray|slate|zinc|stone|neutral)-\d{2,3}|\[#[0-9a-fA-F]{3,8}\]|\[rgba?\()` +
    String.raw`|["'\x60]#[0-9a-fA-F]{3,8}["'\x60]|\brgba?\(`, 'g'),
  // one-off sizes the type scale already has, hand-written shadows
  'arbitrary-size': /\b(?:text-\[\d+(?:\.\d+)?(?:px|rem)\]|shadow-\[[^\]]+\])/g,
  // UPPERCASE tracked labels and 700+ weights
  'shouting-type': /\b(?:uppercase|font-(?:bold|extrabold|black))\b/g,
  // Shell <Select> puts className on its wrapper: control chrome there (a border,
  // radius or height, or a style constant like inputCls / selectClass / fldCls() / INPUT)
  // draws a second box around the select. Only layout classes belong there.
  'select-chrome': new RegExp(
    String.raw`<Select\b(?:(?!</?[A-Za-z])[\s\S])*?className=(?:"[^"]*(?<![\w-])(?:border(?:-[\w-]+)?|rounded(?:-\w+)?|h-(?:9|10|11))(?![\w-])[^"]*"|\{[^}]*(?:(?:[Cc]ls|Class|CLS)\b|\b[A-Z][A-Z0-9_]{2,}\b))`, 'g'),
  // Same for Shell <Input>/<Textarea>/<SearchInput>: border, radius, fill, focus ring or a
  // control height in className (or a style constant) overrides the Shell control look.
  // Size → inputSize="sm", error look → error={…}. `bare` inputs (inside a composite
  // control that draws the frame) are exempt.
  'input-chrome': new RegExp(
    String.raw`<(?:Input|Textarea|SearchInput)\b(?!(?:[^>{]|\{[^{}]*\})*\bbare\b)(?:(?!</?[A-Za-z])[\s\S])*?className=(?:"[^"]*(?<![\w-])(?:border(?:-[\w-]+)?|rounded(?:-\w+)?|bg-[\w-]+|focus:ring(?:-[\w-]+)?|h-(?:7|8|9|10|11))(?![\w-])[^"]*"|\{[^}]*(?:(?:[Cc]ls|Class|CLS)\b|\b[A-Z][A-Z0-9_]{2,}\b|\brounded\b|\bborder-))`, 'g'),
  // A status / category / code badge drawn by hand: a span/div/p whose className has a
  // radius, badge padding (px-1…2.5 + py-0/0.5/px) and a tint (or a colour-table
  // lookup). Use <Badge variant size>. A chip with a remove button is not a badge:
  // mark it data-chip and it is exempt.
  'hand-badge': new RegExp(
    String.raw`<(?:span|div|p)\b(?!(?:[^>{]|\{(?:[^{}]|\{[^{}]*\})*\})*\bdata-chip\b)(?:[^<>{}]|\{(?:[^{}]|\{[^{}]*\})*\})*?className=(?:"|\{)(?=[^>]{0,400}?(?<![\w-])rounded(?:-full|-md|-sm)?(?![\w-]))(?=[^>]{0,400}?(?<![\w-])px-(?:1|1\.5|2|2\.5)(?![\w-]))(?=[^>]{0,400}?(?<![\w-])py-(?:0|0\.5|px)(?![\w-]))(?=[^>]{0,400}?(?:(?<![\w-])bg-(?:success|warning|danger|info|cat\d|primary-\d+|accent-soft|surface-(?:sunken|strong|subtle))|\b\w*(?:STYLE|CLS|COLORS)\b|\b(?:cls|style|tone|badge)\b\s*[\])}]))`, 'g'),
  // A pill with only horizontal padding (px-1…2.5, no py-*, no fixed height) — the shape
  // hand-badge misses (Org Chart "Manager", trace tier pills). Count bubbles carry h-*/min-w-*
  // and are not matched.
  'pill-no-py': new RegExp(
    String.raw`<(?:span|div|p)\b(?!(?:[^>{]|\{(?:[^{}]|\{[^{}]*\})*\})*\bdata-chip\b)(?:[^<>{}]|\{(?:[^{}]|\{[^{}]*\})*\})*?className=(?:"|\{)(?=[^>]{0,400}?(?<![\w-])rounded(?:-full|-md|-sm)?(?![\w-]))(?=[^>]{0,400}?(?<![\w-])px-(?:1|1\.5|2|2\.5)(?![\w-]))(?![^>]{0,400}?(?<![\w-])(?:py-[\d.]+|py-px|h-\d+|min-w-\d+)(?![\w-]))(?=[^>]{0,400}?(?<![\w-])bg-(?:success|warning|danger|info|cat\d|primary-\d+|accent-soft)-?(?:soft|\d+)?(?![\w-]))`, 'g'),
  // The same badge chrome kept in a string constant and joined later
  // (const cls = 'rounded-full px-1.5 py-0.5 text-2xs'; <span className={cn(cls, tint)}>)
  // — invisible to hand-badge, which only reads className. Any '…' / "…" / `…` literal
  // holding a radius + badge padding counts. Cards (rounded-lg, p-3 …) do not match.
  'badge-chrome-string': new RegExp(
    String.raw`(['"\x60])(?=[^'"\x60\n]*?(?<![\w-])rounded(?:-full|-md|-sm)?(?![\w-]))(?=[^'"\x60\n]*?(?<![\w-])px-(?:1|1\.5|2|2\.5)(?![\w-]))(?=[^'"\x60\n]*?(?<![\w-])py-(?:0|0\.5|px)(?![\w-]))[^'"\x60\n]*\1`, 'g'),
  // A card / panel frame drawn by hand: radius + border + the plain surface on a block
  // element. Use <Card> (page section) or <Card inset> (box inside a card). Floating
  // menus (shadow-md/lg), state-coloured / dashed frames are other things and do not
  // match; mark a deliberate exception data-panel.
  'hand-card': new RegExp(
    String.raw`<(?:div|section|article|aside|li)\b(?!(?:[^>{]|\{(?:[^{}]|\{[^{}]*\})*\})*\bdata-panel\b)(?:[^<>{}]|\{(?:[^{}]|\{[^{}]*\})*\})*?className=(?:"|\{)(?=[^>]{0,400}?(?<![\w-])rounded-(?:md|lg|xl|2xl)(?![\w-]))(?=[^>]{0,400}?(?<![\w-])border(?![\w-]))(?=[^>]{0,400}?(?<![\w-])bg-surface(?![\w-]))(?![^>]{0,400}?(?<![\w-])(?:shadow-(?:md|lg|xl|2xl)|border-(?:dashed|line-strong|warning-line|success-line|danger-line|info-line|primary-\d+))(?![\w-]))`, 'g'),
  // The same frame kept in a string constant (const panel = 'rounded-xl border bg-surface …').
  'card-chrome-string': new RegExp(
    String.raw`(['"\x60])(?=[^'"\x60\n]*?(?<![\w-])rounded-(?:md|lg|xl|2xl)(?![\w-]))(?=[^'"\x60\n]*?(?<![\w-])border(?![\w-]))(?=[^'"\x60\n]*?(?<![\w-])bg-surface(?![\w-]))(?![^'"\x60\n]*?(?<![\w-])(?:shadow-(?:md|lg|xl|2xl)|border-(?:dashed|line-strong|warning-line|success-line|danger-line|info-line|primary-\d+))(?![\w-]))[^'"\x60\n]*\1`, 'g'),
  // A filled accent drawn by hand: one class string holding bg-primary-600/700 and
  // text-white, in either order (a dark "+ New" link, a step number, a count bubble).
  // It ignores the theme (Fresh shows it as dark teal, ISS-0302). Use <Button> or
  // bg-accent-fill / hover:bg-accent-fill-hover / text-fg-on-accent-fill.
  // Tints with an opacity (bg-primary-700/10) are not fills and do not count.
  'hand-accent-fill': new RegExp(
    String.raw`(['"\x60])(?=[^'"\x60\n]*?(?<![\w-])bg-primary-(?:600|700)(?![\w-]|\/\d))(?=[^'"\x60\n]*?(?<![\w-])text-white(?![\w-]|\/\d))[^'"\x60\n]*\1`, 'g'),
  // A background put on the table header row by the page (<THead><Tr className="bg-…">).
  // THead draws the header fill and Th the line under it (ISS-0337); a page colour
  // on the row made headers differ page by page. Leave the row bare (UI-TBL-003).
  // ── ISS-0447 (Cassie 23/12): tables and fields too narrow at 1536 px ──
  // Every Table is a fit table (the Shell default). fit={false} is for a matrix or an
  // editor grid that scrolls sideways by design; each one is counted.
  'table-no-fit': /<Table\b(?:(?!<\/?[A-Za-z])[\s\S])*?\bfit=\{false\}/g,
  // A width of the page's own on a Table: min-w-[…], min-w-max or whitespace-nowrap
  // push it wider than its card at 1536 px (Journal Vouchers min-w-[80rem]).
  'table-width-class': new RegExp(
    String.raw`<Table\b(?:(?!<\/?[A-Za-z])[\s\S])*?className=(?:"[^"]*?|\{[^}]*?)(?:(?<![\w-])min-w-\[|(?<![\w-])min-w-max(?![\w-])|(?<![\w-])whitespace-nowrap(?![\w-]))`, 'g'),
  // truncate inside a table cell: in a cell it does not cut, the cell grows (MRP
  // product names), or a value is cut to one line. Use <ClampText> (two lines, hover).
  'cell-truncate': /<(?:Td|Th)\b(?:(?!<\/(?:Td|Th)>)[\s\S])*?(?<![\w-])truncate(?![\w-])/g,
  // An amount inside an element that cuts (truncate / overflow-hidden). Amounts are
  // never cut: make the column as wide as the largest amount.
  'amount-clipped': new RegExp(
    String.raw`className=(?:"[^"]*?|\{[^}]*?)(?<![\w-])(?:truncate|overflow-hidden)(?![\w-])[^<>]*>(?:(?!<\/?[A-Za-z])[\s\S]){0,200}?(?:<Amount\b|\bformat(?:Amount|Money|CAD|Currency)\w*\(|\bmoney\()`, 'g'),
  // An Input / Select narrower than w-40 (sm:w-32 too). The Shell keeps date / month /
  // time fields and Selects at a least width anyway; a short fixed Select (page size,
  // Yes / No) says so with narrow and is not counted.
  'narrow-control': new RegExp(
    String.raw`<(?:Input|Select|SearchInput)\b(?!(?:(?!<\/?[A-Za-z])[\s\S])*?\bnarrow\b)(?:(?!<\/?[A-Za-z])[\s\S])*?className=(?:"[^"]*?|\{[^}]*?)(?<![\w-])(?:[a-z]+:)?w-(?:[0-9]|[1-3][0-9])(?:\.5)?(?![\w.-])`, 'g'),
  'thead-row-bg': new RegExp(
    String.raw`<THead\b(?:[^<>{}]|\{(?:[^{}]|\{[^{}]*\})*\})*>\s*<Tr\b(?:[^<>{}]|\{(?:[^{}]|\{[^{}]*\})*\})*?className=(?:"|\{)(?=[^>]{0,400}?(?<![\w-])bg-)`, 'g'),
  // ── Codes and ids on screen (ISS-0452, baselines from 23/12) ──
  // A part of an id as a reference ("PO a5f40064"): the Shell docRef shows
  // "(no number)" instead (UI-USER-001).
  'id-fragment': /(?:\.id|\w_id|\wId)\??\.slice\(\s*0\s*,\s*8\s*\)/g,
  // MAP[key] ?? key prints the raw code when a label is missing: the Shell
  // labelOf(MAP, key) turns it into words and warns in development.
  'label-fallback': /\b[A-Z][A-Z0-9_]*\[([\w$.?]+)(?:\s+as\s+\w+)?\]\s*\?\?\s*\1\b(?![.\w$(\[])/g,
  // CSS capitalize on a value ("Partially_received", "In_review"): the
  // status table / humanizeCode gives the words.
  'css-capitalize': /(?<![\w-])capitalize(?![\w-])/g,
  // A status printed as it is stored: {po.status}</…>.
  'raw-status': /\{\s*[\w$]+(?:\??\.[\w$]+)*\??\.status\s*\}(?=\s*<)/g,
  // A page-level status table (const PO_STATUS_LABELS = {…}): one table per
  // document type, shared by every page, is the goal.
  'local-status-table': /^(?:export[ \t]+)?const[ \t]+\w*STATUS\w*[ \t]*(?::[^=\n]+)?=[ \t]*\{/gm,
  // emoji as icons / decoration
  'emoji': /[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}\u{2B50}\u{2705}\u{274C}\u{2B06}\u{27A1}]/gu,
}

/** Frontends = top-level dirs whose package.json depends on @uniops/shell. */
export function apps() {
  return readdirSync(ROOT).filter((d) => {
    const pkg = join(ROOT, d, 'package.json')
    if (!existsSync(pkg) || !existsSync(join(ROOT, d, 'src'))) return false
    try {
      const j = JSON.parse(readFileSync(pkg, 'utf8'))
      return !!({ ...j.dependencies, ...j.devDependencies })['@uniops/shell']
    } catch { return false }
  }).sort()
}

function walk(dir, out = []) {
  for (const name of readdirSync(dir)) {
    if (name === 'node_modules' || name === '_retired' || name.startsWith('.')) continue
    const p = join(dir, name)
    const s = statSync(p)
    if (s.isDirectory()) walk(p, out)
    else if (/\.tsx$/.test(name) && !/\.(test|spec|stories)\.tsx$/.test(name)) out.push(p)
  }
  return out
}

/** Strip comments so prose like "the old <button>" does not count. */
export function code(src) {
  return src
    // A block comment starts after whitespace or punctuation, never mid-string:
    // accept="image/*" must not swallow the rest of the file.
    .replace(/(^|[\s{(,;=])\/\*[\s\S]*?\*\//g, '$1')
    .replace(/(^|[^:"'`\\])\/\/[^\n]*/g, '$1')
    .replace(/\{\s*\/\*[\s\S]*?\*\/\s*\}/g, '')
}

export function measure() {
  const result = {}
  for (const app of apps()) {
    for (const file of walk(join(ROOT, app, 'src'))) {
      const src = code(readFileSync(file, 'utf8'))
      const counts = {}
      for (const [k, re] of Object.entries(METRICS)) {
        const n = (src.match(re) || []).length
        if (n) counts[k] = n
      }
      if (Object.keys(counts).length) result[relative(ROOT, file).split('\\').join('/')] = counts
    }
  }
  return result
}

export function loadBaseline() {
  return existsSync(BASELINE) ? JSON.parse(readFileSync(BASELINE, 'utf8')).files ?? {} : {}
}

/** Files/metrics whose count rose above the baseline. */
export function regressions(current, baseline) {
  const out = []
  for (const [file, counts] of Object.entries(current)) {
    for (const [metric, n] of Object.entries(counts)) {
      const allowed = baseline[file]?.[metric] ?? 0
      if (n > allowed) out.push({ file, metric, allowed, now: n })
    }
  }
  return out
}

function totals(map) {
  const t = {}
  for (const [file, counts] of Object.entries(map)) {
    const app = file.split('/')[0]
    t[app] ??= {}
    for (const [k, n] of Object.entries(counts)) t[app][k] = (t[app][k] ?? 0) + n
  }
  return t
}

function writeBaseline(map) {
  const sorted = Object.fromEntries(Object.keys(map).sort().map((k) => [k, map[k]]))
  writeFileSync(BASELINE, JSON.stringify({
    $comment: 'UI ratchet baseline — counts may only go down. Regenerate with: node scripts/ui-guard.mjs --update',
    totals: totals(sorted),
    files: sorted,
  }, null, 1) + '\n')
}

function main(argv) {
  const current = measure()
  const baseline = loadBaseline()
  if (argv.includes('--report')) {
    console.table(totals(current))
    return 0
  }
  const adoptAt = argv.indexOf('--adopt')
  if (adoptAt >= 0) {
    const prefix = argv[adoptAt + 1]
    if (!prefix) { console.error('--adopt needs a path prefix, e.g. --adopt ehs/'); return 1 }
    const next = { ...baseline }
    let n = 0
    for (const [file, counts] of Object.entries(current)) {
      if (file.startsWith(prefix)) { next[file] = counts; n++ }
    }
    writeBaseline(next)
    console.log(`adopted ${n} files under ${prefix}`)
    return 0
  }
  if (argv.includes('--update')) {
    if (!existsSync(BASELINE) || argv.includes('--init')) { writeBaseline(current); console.log('baseline written'); return 0 }
    const bad = regressions(current, baseline)
    if (bad.length) { print(bad); console.error('\nRefusing to raise the baseline. Use Shell components instead.'); return 1 }
    // lower only: keep min(current, baseline); files now clean drop out
    const next = {}
    for (const [file, counts] of Object.entries(current)) next[file] = counts
    writeBaseline(next)
    console.log('baseline lowered')
    return 0
  }
  const bad = regressions(current, baseline)
  if (bad.length) { print(bad); return 1 }
  console.log(`ui-guard: OK (${Object.keys(current).length} files with legacy UI, none got worse)`)
  return 0
}

function print(bad) {
  console.error('ui-guard: these files added hand-drawn UI — use @uniops/shell components / semantic tokens:\n')
  for (const b of bad) console.error(`  ${b.file}  ${b.metric}: ${b.allowed} -> ${b.now}`)
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  process.exit(main(process.argv.slice(2)))
}

/**
 * A small Markdown renderer for Assistant replies (ISS-0012).
 *
 * The model answers in Markdown — bold, lists, tables — and the panel printed
 * it raw: "**Issued**", "| 协议号 | 标题 |", "|------|". This renders the subset
 * the replies actually use, and nothing else.
 *
 * Deliberately not a library and not HTML: every piece becomes a React element
 * whose text React escapes, so a reply (which can quote vendor names, titles,
 * comments other people typed) can never inject markup. No links, no images,
 * no raw HTML — anything outside the subset is shown as the text it is.
 *
 * Supported: paragraphs and line breaks, # / ## / ### headings, "-" / "*" /
 * "1." lists, pipe tables (header + --- separator row), **bold**, *italic*,
 * `code`. Tables are drawn by AnswerTable (table.tsx).
 */
import type { ReactNode } from 'react'
import { AnswerTable } from './table'

const TABLE_SEP = /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/
const BULLET = /^\s*[-*•]\s+(.*)$/
const NUMBERED = /^\s*(\d+)[.)]\s+(.*)$/
const HEADING = /^\s*(#{1,4})\s+(.*)$/

function cells(line: string): string[] {
  let s = line.trim()
  if (s.startsWith('|')) s = s.slice(1)
  if (s.endsWith('|') && !s.endsWith('\\|')) s = s.slice(0, -1)
  // An escaped "\|" is a character of the cell, not a cell border (ISS-0454).
  return s.split(/(?<!\\)\|/).map((c) => c.trim())
}

// A backslash before one of these is the character itself, not markup: the server
// escapes the asterisks of data it quotes ("\*\*\* RUSH \*\*\*", ISS-0454). Each
// escape is swapped for a private-use stand-in while the markup is read, then back.
const ESCAPE = /\\([\\*`|_])/g
const STAND_IN = 0xe000
const ESCAPABLE = '\\*`|_'

function hideEscapes(text: string): string {
  return text.replace(ESCAPE, (_m, c: string) => String.fromCharCode(STAND_IN + ESCAPABLE.indexOf(c)))
}

function showEscapes(text: string): string {
  return text.replace(/[\ue000-\ue004]/g, (c) => ESCAPABLE[c.charCodeAt(0) - STAND_IN])
}

/** A cell's or line's text with its escapes read: "\*" is "*". */
export function unescapeMarkup(text: string): string {
  return showEscapes(hideEscapes(text ?? ''))
}

/** **bold**, *italic*, `code` — in that order of precedence; "\*" is a plain "*". */
export function renderInline(raw: string, keyBase = 'i'): ReactNode[] {
  const text = hideEscapes(raw ?? '')
  const out: ReactNode[] = []
  const re = /(`[^`\n]+`)|(\*\*[^*\n]+?\*\*)|(\*[^*\s][^*\n]*?\*)/g
  let last = 0
  let m: RegExpExecArray | null
  let n = 0
  while ((m = re.exec(text)) !== null) {
    if (m.index > last) out.push(showEscapes(text.slice(last, m.index)))
    const tok = m[0]
    const key = `${keyBase}-${n++}`
    if (m[1]) out.push(<code key={key} className="rounded bg-surface-strong/70 px-1 font-mono text-[0.85em]">{showEscapes(tok.slice(1, -1))}</code>)
    else if (m[2]) out.push(<strong key={key} className="font-semibold">{showEscapes(tok.slice(2, -2))}</strong>)
    else out.push(<em key={key}>{showEscapes(tok.slice(1, -1))}</em>)
    last = m.index + tok.length
  }
  if (last < text.length) out.push(showEscapes(text.slice(last)))
  return out
}

type Block =
  | { kind: 'p'; lines: string[] }
  | { kind: 'h'; level: number; text: string }
  | { kind: 'ul'; items: string[] }
  | { kind: 'ol'; start: number; items: string[] }
  | { kind: 'table'; head: string[]; rows: string[][] }

export function parseBlocks(text: string): Block[] {
  const lines = (text ?? '').replace(/\r\n?/g, '\n').split('\n')
  const blocks: Block[] = []
  let i = 0
  while (i < lines.length) {
    const line = lines[i]
    if (!line.trim()) { i++; continue }

    // A table needs a header row AND a separator row right under it; a lone
    // line containing "|" is ordinary text.
    if (line.includes('|') && i + 1 < lines.length && TABLE_SEP.test(lines[i + 1])) {
      const head = cells(line)
      const rows: string[][] = []
      i += 2
      while (i < lines.length && lines[i].includes('|') && lines[i].trim()) {
        rows.push(cells(lines[i]))
        i++
      }
      blocks.push({ kind: 'table', head, rows })
      continue
    }
    const h = HEADING.exec(line)
    if (h) { blocks.push({ kind: 'h', level: h[1].length, text: h[2] }); i++; continue }
    if (BULLET.test(line)) {
      const items: string[] = []
      while (i < lines.length && BULLET.test(lines[i])) { items.push(BULLET.exec(lines[i])![1]); i++ }
      blocks.push({ kind: 'ul', items })
      continue
    }
    if (NUMBERED.test(line)) {
      const start = Number(NUMBERED.exec(line)![1])
      const items: string[] = []
      while (i < lines.length && NUMBERED.test(lines[i])) { items.push(NUMBERED.exec(lines[i])![2]); i++ }
      blocks.push({ kind: 'ol', start, items })
      continue
    }
    const para: string[] = []
    while (i < lines.length && lines[i].trim() && !HEADING.test(lines[i]) && !BULLET.test(lines[i])
           && !NUMBERED.test(lines[i])
           && !(lines[i].includes('|') && i + 1 < lines.length && TABLE_SEP.test(lines[i + 1]))) {
      para.push(lines[i]); i++
    }
    blocks.push({ kind: 'p', lines: para })
  }
  return blocks
}

export function Markdown({ text, resultRows }: {
  text: string
  /** How many rows the answer's whole result has, when known (see AnswerTable). */
  resultRows?: number | null
}) {
  const blocks = parseBlocks(text)
  return (
    <div className="space-y-2 break-words">
      {blocks.map((b, bi) => {
        const k = `b${bi}`
        switch (b.kind) {
          case 'h':
            return <p key={k} className="font-semibold text-fg">{renderInline(b.text, k)}</p>
          case 'ul':
            return (
              <ul key={k} className="list-disc space-y-0.5 pl-5">
                {b.items.map((it, ii) => <li key={ii}>{renderInline(it, `${k}-${ii}`)}</li>)}
              </ul>
            )
          case 'ol':
            return (
              <ol key={k} start={b.start} className="list-decimal space-y-0.5 pl-5">
                {b.items.map((it, ii) => <li key={ii}>{renderInline(it, `${k}-${ii}`)}</li>)}
              </ol>
            )
          case 'table':
            // Collapsible, sortable, filterable (ISS-0111).
            return <AnswerTable key={k} head={b.head} rows={b.rows} resultRows={resultRows} keyBase={k} />
          default:
            return (
              <p key={k}>
                {b.lines.map((l, li) => (
                  <span key={li}>{li > 0 && <br />}{renderInline(l, `${k}-${li}`)}</span>
                ))}
              </p>
            )
        }
      })}
    </div>
  )
}

// Rows as a CSV file made in the browser (what a page shows, e.g. a tree table's open rows). The server's exports do
// the same: a cell quoted when it must be, and one a spreadsheet would run as a formula kept as text (a leading ').

const FORMULA_START = ['=', '+', '-', '@', '\t', '\r']

function cell(v: string): string {
  const safe = FORMULA_START.some((c) => v.startsWith(c)) && !/^-?\d+(\.\d+)?$/.test(v) ? `'${v}` : v
  return /[",\n\r]/.test(safe) ? `"${safe.replace(/"/g, '""')}"` : safe
}

/** CSV text (CRLF lines, as spreadsheets expect). */
export const csvText = (rows: string[][]): string => rows.map((r) => r.map(cell).join(',')).join('\r\n') + '\r\n'

/** A CSV file to save (saveFile), with a BOM so a spreadsheet reads it as UTF-8. */
export const csvFile = (rows: string[][], name: string) => ({
  blob: new Blob(['﻿', csvText(rows)], { type: 'text/csv;charset=utf-8' }), name, type: 'text/csv',
})

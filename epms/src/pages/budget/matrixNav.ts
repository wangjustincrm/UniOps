/**
 * Keyboard navigation of the breakdown matrix (BUDGET.md BPLAN-004, ISS-0389).
 *
 * The cells used to be number fields, so the up / down arrows stepped the
 * amount by 0.01 — 100 became 99.99 and was saved — and left / right / Enter
 * did nothing. Now: up / down / Enter move a row, left / right move a column
 * once the caret is at the edge of the text, like a spreadsheet. Cells that
 * cannot be edited (inactive factor values, sums) are skipped.
 */

export type MatrixKey = 'ArrowUp' | 'ArrowDown' | 'ArrowLeft' | 'ArrowRight' | 'Enter'

export interface MatrixPos { row: number; col: number }

/** Whether a key press in a cell is a move. Left / right only move when the
 *  caret is already at that end of the text (or the whole text is selected),
 *  so they still move the caret inside a number being typed. */
export function isMatrixMove(
  key: string, caret: { start: number | null; end: number | null; length: number },
): key is MatrixKey {
  if (key === 'ArrowUp' || key === 'ArrowDown' || key === 'Enter') return true
  if (key !== 'ArrowLeft' && key !== 'ArrowRight') return false
  const { start, end, length } = caret
  if (start === null || end === null) return true
  if (start === 0 && end === length) return true          // whole text selected
  return key === 'ArrowLeft' ? start === 0 && end === 0 : start === length && end === length
}

/** The next editable cell from `from` in the key's direction, or null at the
 *  edge of the matrix. `editable(row, col)` says whether a cell takes input. */
export function nextMatrixCell(
  key: MatrixKey, from: MatrixPos, rows: number, cols: number,
  editable: (row: number, col: number) => boolean,
): MatrixPos | null {
  const [dr, dc] = key === 'ArrowUp' ? [-1, 0]
    : key === 'ArrowLeft' ? [0, -1]
    : key === 'ArrowRight' ? [0, 1]
    : [1, 0]                                             // ArrowDown, Enter
  let { row, col } = from
  for (;;) {
    row += dr
    col += dc
    if (row < 0 || row >= rows || col < 0 || col >= cols) return null
    if (editable(row, col)) return { row, col }
  }
}

import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import { isMatrixMove, nextMatrixCell } from './matrixNav'

// ISS-0389 point 2 / BPLAN-004: arrow keys move between cells, never change an amount.
describe('breakdown matrix keyboard navigation', () => {
  const all = () => true

  it('moves one cell in the direction of the key', () => {
    expect(nextMatrixCell('ArrowDown', { row: 0, col: 1 }, 3, 3, all)).toEqual({ row: 1, col: 1 })
    expect(nextMatrixCell('Enter', { row: 0, col: 1 }, 3, 3, all)).toEqual({ row: 1, col: 1 })
    expect(nextMatrixCell('ArrowUp', { row: 2, col: 1 }, 3, 3, all)).toEqual({ row: 1, col: 1 })
    expect(nextMatrixCell('ArrowLeft', { row: 1, col: 1 }, 3, 3, all)).toEqual({ row: 1, col: 0 })
    expect(nextMatrixCell('ArrowRight', { row: 1, col: 1 }, 3, 3, all)).toEqual({ row: 1, col: 2 })
  })

  it('stops at the edge', () => {
    expect(nextMatrixCell('ArrowUp', { row: 0, col: 0 }, 3, 3, all)).toBeNull()
    expect(nextMatrixCell('ArrowRight', { row: 0, col: 2 }, 3, 3, all)).toBeNull()
  })

  it('skips cells that take no input (inactive values, sums)', () => {
    const editable = (_r: number, c: number) => c !== 1
    expect(nextMatrixCell('ArrowRight', { row: 0, col: 0 }, 2, 3, editable)).toEqual({ row: 0, col: 2 })
    expect(nextMatrixCell('ArrowDown', { row: 0, col: 1 }, 2, 3, editable)).toBeNull()
  })

  it('left / right move the caret inside the text until it reaches the end', () => {
    expect(isMatrixMove('ArrowLeft', { start: 2, end: 2, length: 3 })).toBe(false)
    expect(isMatrixMove('ArrowLeft', { start: 0, end: 0, length: 3 })).toBe(true)
    expect(isMatrixMove('ArrowRight', { start: 1, end: 1, length: 3 })).toBe(false)
    expect(isMatrixMove('ArrowRight', { start: 3, end: 3, length: 3 })).toBe(true)
    expect(isMatrixMove('ArrowRight', { start: 0, end: 3, length: 3 })).toBe(true)
    expect(isMatrixMove('ArrowDown', { start: 1, end: 1, length: 3 })).toBe(true)
    expect(isMatrixMove('Tab', { start: 1, end: 1, length: 3 })).toBe(false)
  })

  it('the matrix cells are text fields, so the browser never steps the amount', () => {
    const src = fs.readFileSync(path.join(__dirname, 'BreakdownMatrixModal.tsx'), 'utf8')
    const cell = src.slice(src.indexOf('function EditableCell'), src.indexOf('// ── Spread menu'))
    expect(cell).not.toMatch(/type="number"/)
    expect(cell).toMatch(/nextMatrixCell/)
  })
})

import { describe, expect, it, vi } from 'vitest'
import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { DeltaBadge, LineChart, StackedBarChart, compactNumber, type BarColumn } from '@/platform-ui'
import { niceScale } from './primitives/chartKit'

const series = [{ key: 'a', label: 'Alpha' }, { key: 'b', label: 'Beta' }]
const columns: BarColumn[] = [
  { key: 'w1', label: 'Week 1', tick: 'W1', values: { a: 10, b: 5 } },
  { key: 'w2', label: 'Week 2', tick: 'W2', values: { a: 0, b: 7 }, highlight: true },
  { key: 'w3', label: 'Week 3', tick: 'W3', values: {} },
]

describe('chart scale and numbers', () => {
  it('rounds the axis up to a nice top with about four steps', () => {
    expect(niceScale(0)).toEqual({ top: 1, ticks: [0] })
    expect(niceScale(9)).toEqual({ top: 10, ticks: [0, 2.5, 5, 7.5, 10] })
    expect(niceScale(1_234_567).top).toBe(1_500_000)
    expect(compactNumber(950)).toBe('950')
    expect(compactNumber(12_400)).toBe('12K')
    expect(compactNumber(1_250_000)).toBe('1.3M')
    expect(compactNumber(2.5)).toBe('2.5')
  })
})

describe('StackedBarChart', () => {
  it('names every bar, opens one by keyboard and a segment by click, and gives the numbers as a table', () => {
    const onOpen = vi.fn()
    render(<StackedBarChart label="Weekly totals" series={series} columns={columns} onOpen={onOpen} />)
    const chart = screen.getByRole('group', { name: 'Weekly totals' })
    const bars = within(chart).getAllByRole('button')
    expect(bars.map((b) => b.getAttribute('aria-label'))).toEqual([
      'Week 1: Alpha 10, Beta 5; total 15', 'Week 2: Beta 7; total 7', 'Week 3: nothing; total 0'])
    expect(bars.map((b) => b.tabIndex)).toEqual([0, -1, -1])  // one tab stop
    act(() => bars[0].focus())
    fireEvent.keyDown(bars[0], { key: 'ArrowRight' })
    expect(document.activeElement).toBe(bars[1])
    expect(bars.map((b) => b.tabIndex)).toEqual([-1, 0, -1])
    fireEvent.keyDown(bars[1], { key: 'End' })
    expect(document.activeElement).toBe(bars[2])
    fireEvent.keyDown(bars[2], { key: 'Enter' })
    expect(onOpen).toHaveBeenLastCalledWith(columns[2])
    fireEvent.click(bars[0].querySelector('[data-series="b"]')!)
    expect(onOpen).toHaveBeenLastCalledWith(columns[0], 'b')
    expect(onOpen).toHaveBeenCalledTimes(2)  // the segment's click does not also open the whole bar
    const table = screen.getByRole('table', { name: 'Weekly totals' })
    expect(within(table).getAllByRole('row')[1]).toHaveTextContent('Week 110515')
    expect(screen.getByRole('list', { name: 'Legend' })).toHaveTextContent('AlphaBeta')
  })

  it('shows the hovered bar in a tooltip; without onOpen it is a picture with no tab stop', () => {
    render(<StackedBarChart label="Sizes" series={[{ key: 'n', label: 'Orders' }]} columns={[{ key: '1', label: '1 can', tick: '1', values: { n: 3 } }]} />)
    const chart = screen.getByRole('img', { name: 'Sizes' })
    expect(within(chart).queryAllByRole('button')).toHaveLength(0)
    expect(screen.queryByRole('list', { name: 'Legend' })).toBeNull()  // one series: no legend
    fireEvent.mouseEnter(chart.querySelector('g:not([aria-hidden])')!)
    expect(document.querySelector('div.absolute')).toHaveTextContent('1 canOrders3Total3')
  })
})

describe('LineChart', () => {
  it('a point opens by keyboard; a missing value reads "none"', () => {
    const onOpen = vi.fn()
    const points = [{ key: 'p1', label: 'Week 1' }, { key: 'p2', label: 'Week 2' }]
    render(<LineChart label="Units" points={points} onOpen={onOpen}
      series={[{ key: 'x', label: 'Stage 1', values: [4, null] }, { key: 'y', label: 'Stage 3', values: [1, 2] }]} />)
    const marks = within(screen.getByRole('group', { name: 'Units' })).getAllByRole('button')
    expect(marks[1]).toHaveAttribute('aria-label', 'Week 2: Stage 1 none, Stage 3 2')
    act(() => marks[0].focus())
    fireEvent.keyDown(marks[0], { key: 'ArrowRight' })
    fireEvent.keyDown(document.activeElement!, { key: ' ' })
    expect(onOpen).toHaveBeenCalledWith(points[1], 1)
    expect(within(screen.getByRole('table', { name: 'Units' })).getAllByRole('row')[2]).toHaveTextContent('Week 2—2')
  })
})

describe('DeltaBadge', () => {
  it('says up, down, new or nothing to compare — in words for a screen reader', () => {
    const { rerender } = render(<DeltaBadge current={110} base={100} label="vs LY" title="last year" />)
    expect(screen.getByText('▲ 10.0%')).toBeInTheDocument()
    expect(screen.getByText('up 10.0% compared with last year')).toBeInTheDocument()
    rerender(<DeltaBadge current={50} base={100} label="vs LY" />)
    expect(screen.getByText('▼ 50.0%')).toBeInTheDocument()
    rerender(<DeltaBadge current={5} base={0} label="vs LY" />)
    expect(screen.getByText('new')).toBeInTheDocument()
    rerender(<DeltaBadge current={null} base={100} label="vs LY" />)
    expect(screen.getByText('—')).toBeInTheDocument()
  })
})

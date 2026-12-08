/**
 * The UniOps table. Every list and grid renders through these parts, so the
 * header style, row height, hover/selection states and the locked header are
 * the same on every screen (rule: every list sorts and locks its header).
 *
 *   <TableScroll>                       // box: header sticks inside the box
 *     <Table>
 *       <THead><Tr><SortTh …/><Th align="right">Amount</Th></Tr></THead>
 *       <TBody>{rows.map(r => <Tr key={r.id} onClick={…}><Td>…</Td></Tr>)}</TBody>
 *     </Table>
 *   </TableScroll>
 *
 * scroll="page" lets a narrow table scroll with the page instead; the header
 * then sticks at `stickyTop` (e.g. below a filter bar). scroll="x" scrolls only
 * sideways inside the box and lets the rows scroll with the page (a list inside
 * a Card).
 *
 * <Table fit> is for a wide list that must show every column at the usual
 * desktop width (1920 at 125 %) without scrolling sideways: cells are a little
 * tighter (12 px a side instead of 16), headers stay on one line, and long
 * values go in <ClampText> (two lines, full text on hover) instead of being
 * cut to one. Give the actions column pin="end" on its <Th> and <Td>: when a
 * narrower window does scroll, it stays in reach on the right with a thin rule
 * on its left. While the whole table fits, the column is not set apart at all
 * (no rule), so a wide card shows no gap before a line (ISS-0322). Put two or
 * more buttons of that column in <TableActions>: side by side while the table
 * fits, one above the other while it scrolls, so the pinned column stays narrow.
 */
import React, { createContext, useContext, useEffect, useRef, useState } from 'react'
import { cn } from '../lib/cn'

type Density = 'compact' | 'normal'
const DensityCtx = createContext<Density>('normal')
const FitCtx = createContext(false)

export interface TableScrollProps {
  children: React.ReactNode
  className?: string
  /** box (default): own scroll area with a max height. page: scrolls with the
   *  page. x: sideways only, rows scroll with the page. */
  scroll?: 'box' | 'page' | 'x'
  /** Tailwind max-height class for scroll="box". */
  maxHeight?: string
  /** No outer border/radius, for a table that sits inside a Card. */
  bare?: boolean
}

export function TableScroll({ children, className, scroll = 'box', maxHeight = 'max-h-[calc(100vh-15rem)]', bare }: TableScrollProps) {
  return (
    <div
      className={cn(
        !bare && 'rounded-xl border border-line-subtle bg-surface',
        scroll === 'box' ? cn('overflow-auto', maxHeight) : scroll === 'x' ? 'overflow-x-auto' : 'overflow-x-clip',
        className,
      )}
    >
      {children}
    </div>
  )
}

export interface TableProps extends React.TableHTMLAttributes<HTMLTableElement> {
  density?: Density
  /** Fit the card at desktop width: tighter cells (see top). */
  fit?: boolean
}

/** True while the box the table scrolls in (its nearest ancestor that scrolls
 *  sideways) is narrower than the table. Marks the table data-overflowing, which
 *  is what draws the rule beside a pinned column and stacks <TableActions>.
 *
 *  The width is always measured as the table looks while it fits (buttons side
 *  by side): stacking makes the table narrower, and judging by that narrower
 *  table would switch the stacking off again, then on, and so on. The
 *  attribute is taken off and put back in the same task, so nothing is drawn
 *  in between. */
function useOverflowX(ref: React.RefObject<HTMLTableElement | null>, on: boolean) {
  const [over, setOver] = useState(false)
  useEffect(() => {
    const el = ref.current
    if (!on || !el || typeof ResizeObserver === 'undefined') return
    let box = el.parentElement
    while (box && !/(auto|scroll)/.test(getComputedStyle(box).overflowX)) box = box.parentElement
    if (!box) return
    const b = box
    const check = () => {
      const marked = el.hasAttribute('data-overflowing')
      if (marked) el.removeAttribute('data-overflowing')
      const tooWide = b.scrollWidth > b.clientWidth + 1
      if (marked) el.setAttribute('data-overflowing', 'true')
      setOver(tooWide)
    }
    const ro = new ResizeObserver(check)
    ro.observe(b)
    ro.observe(el)
    check()
    return () => ro.disconnect()
  }, [ref, on])
  return over
}

export function Table({ density = 'normal', fit = false, className, children, ...props }: TableProps) {
  const ref = useRef<HTMLTableElement>(null)
  const overflowing = useOverflowX(ref, fit)
  return (
    <DensityCtx.Provider value={density}>
      <FitCtx.Provider value={fit}>
        <table ref={ref} data-overflowing={overflowing || undefined} className={cn('w-full border-collapse text-sm', className)} {...props}>{children}</table>
      </FitCtx.Provider>
    </DensityCtx.Provider>
  )
}

export function THead({ className, children, stickyTop, ...props }: React.HTMLAttributes<HTMLTableSectionElement> & { stickyTop?: string }) {
  return (
    <thead
      className={cn('sticky z-10 bg-surface-subtle shadow-[inset_0_-1px_0_var(--color-line)]', stickyTop ?? 'top-0', className)}
      {...props}
    >
      {children}
    </thead>
  )
}

export function TBody({ className, children, ...props }: React.HTMLAttributes<HTMLTableSectionElement>) {
  return <tbody className={cn('divide-y divide-line-subtle', className)} {...props}>{children}</tbody>
}

export function TFoot({ className, children, ...props }: React.HTMLAttributes<HTMLTableSectionElement>) {
  return (
    <tfoot className={cn('bg-surface-subtle font-medium shadow-[inset_0_1px_0_var(--color-line)]', className)} {...props}>
      {children}
    </tfoot>
  )
}

export interface TrProps extends React.HTMLAttributes<HTMLTableRowElement> {
  selected?: boolean
  /** Rows that open something on click get hover + pointer. Implied by onClick. */
  interactive?: boolean
  muted?: boolean
}

export const Tr = React.forwardRef<HTMLTableRowElement, TrProps>(function Tr(
  { selected, interactive, muted, className, children, ...props }, ref,
) {
  const clickable = interactive ?? !!props.onClick
  return (
    <tr
      ref={ref}
      aria-selected={selected || undefined}
      data-interactive={clickable || undefined}
      className={cn(
        'transition-colors duration-100',
        clickable && 'cursor-pointer hover:bg-surface-subtle',
        selected && 'bg-accent-soft hover:bg-accent-soft',
        muted && 'text-fg-muted',
        className,
      )}
      {...props}
    >
      {children}
    </tr>
  )
})

type Align = 'left' | 'right' | 'center'
const alignClass = (a?: Align) => (a === 'right' ? 'text-right' : a === 'center' ? 'text-center' : 'text-left')

/** Header cell classes, shared with SortTh. Sentence case, quiet, one size.
 *  In a fit table the cell is a little tighter. */
export function thClass(density: Density = 'normal', align?: Align, fit = false) {
  return cn(
    'whitespace-nowrap text-xs font-medium text-fg-muted align-bottom',
    fit
      ? (density === 'compact' ? 'px-2 py-2' : 'px-3 py-2.5')
      : (density === 'compact' ? 'px-3 py-2' : 'px-4 py-2.5'),
    alignClass(align),
  )
}

/** Every header cell draws its own bottom line (ISS-0337). A page that colours
 *  the header row (<Tr className="bg-…">) paints over the THead inset line, and
 *  then only the pinned Actions header, which draws its own, kept a line. A
 *  cell that sets its own bottom border (border-b…) keeps just that one, so
 *  there is never a double line. Used by Th and SortTh. */
const HEAD_RULE = 'shadow-[inset_0_-1px_0_var(--color-line)]'
export function headRule(className?: string) {
  return /(^|\s)border-b(-|\s|$)/.test(className ?? '') ? undefined : HEAD_RULE
}

/** The pinned actions column (pin="end"): stays on the right while the table
 *  scrolls sideways. Opaque, so the columns sliding underneath do not show
 *  through; the thin rule on its left edge shows only while the table is too
 *  wide for its box (data-overflowing). The body cell follows the row's hover
 *  and selected colours. */
const PIN_RULE = '[[data-overflowing]_&]:shadow-[inset_1px_0_0_var(--color-line)]'
// The pinned header cell paints its own bottom line: its background would
// otherwise cover the THead inset line (ISS-0324 point 2).
const PIN_END_HEAD = cn(
  'sticky right-0 z-[2] bg-surface-subtle shadow-[inset_0_-1px_0_var(--color-line)]',
  '[[data-overflowing]_&]:shadow-[inset_1px_0_0_var(--color-line),inset_0_-1px_0_var(--color-line)]',
)
const PIN_END_CELL = cn(
  'sticky right-0 z-[1] bg-surface',
  PIN_RULE,
  '[tr[data-interactive]:hover>&]:bg-surface-subtle [tr[aria-selected=true]>&]:bg-accent-soft',
)

export interface ThProps extends React.ThHTMLAttributes<HTMLTableCellElement> {
  align?: Align
  /** "end": pin this column on the right (the actions column of a fit table). */
  pin?: 'end'
}

export const Th = React.forwardRef<HTMLTableCellElement, ThProps>(function Th({ align, pin, className, children, ...props }, ref) {
  const density = useContext(DensityCtx)
  const fit = useContext(FitCtx)
  return <th ref={ref} scope="col" className={cn(thClass(density, align, fit), headRule(className), pin === 'end' && PIN_END_HEAD, className)} {...props}>{children}</th>
})

export interface TdProps extends React.TdHTMLAttributes<HTMLTableCellElement> {
  align?: Align
  /** Figures: tabular, right-aligned, mono. */
  numeric?: boolean
  /** Secondary text in the row (dates, codes, meta). */
  muted?: boolean
  /** "end": pin this column on the right (the actions column of a fit table). */
  pin?: 'end'
}

export const Td = React.forwardRef<HTMLTableCellElement, TdProps>(function Td(
  { align, numeric, muted, pin, className, children, ...props }, ref,
) {
  const density = useContext(DensityCtx)
  const fit = useContext(FitCtx)
  return (
    <td
      ref={ref}
      className={cn(
        fit
          ? (density === 'compact' ? 'px-2 py-2' : 'px-3 py-3')
          : (density === 'compact' ? 'px-3 py-2' : 'px-4 py-3'),
        alignClass(numeric ? 'right' : align),
        numeric && 'whitespace-nowrap font-mono tabular-nums',
        muted ? 'text-fg-muted' : 'text-fg',
        pin === 'end' && PIN_END_CELL,
        className,
      )}
      {...props}
    >
      {children}
    </td>
  )
})

export interface TableActionsProps {
  children: React.ReactNode
  /** "end" for a right-aligned actions column. */
  align?: 'start' | 'end'
  className?: string
}

/** The buttons of a pinned actions cell (<Td pin="end">). While the whole table
 *  fits they sit side by side; while the table is too wide and scrolls sideways
 *  (the thin rule shows) they stack in one column of equal width, so the pinned
 *  column takes as little of a narrow window as it can. */
export function TableActions({ children, align = 'start', className }: TableActionsProps) {
  return (
    <div
      data-table-actions=""
      className={cn(
        'flex items-center gap-2',
        align === 'end' && 'justify-end',
        '[[data-overflowing]_&]:flex-col [[data-overflowing]_&]:items-stretch [[data-overflowing]_&]:gap-1.5',
        className,
      )}
    >
      {children}
    </div>
  )
}

/** One full-width row for loading / empty / error states inside TBody. */
export function TableMessage({ colSpan, children, className }: { colSpan: number; children: React.ReactNode; className?: string }) {
  return (
    <tr>
      <td colSpan={colSpan} className={cn('px-4 py-10 text-center text-sm text-fg-muted', className)}>{children}</td>
    </tr>
  )
}

export function useTableDensity() { return useContext(DensityCtx) }
export function useTableFit() { return useContext(FitCtx) }

export interface ClampTextProps {
  children: React.ReactNode
  /** Most lines shown before the text ends in "…" (default 2). */
  lines?: 1 | 2 | 3
  /** Hover text; defaults to the text itself when it is a string. */
  title?: string
  className?: string
}

/** A long value in a table cell (a vendor or document title): wraps to at most
 *  `lines` lines instead of being cut to one, full text on hover (ISS-0322). */
export function ClampText({ children, lines = 2, title, className }: ClampTextProps) {
  return (
    <span
      title={title ?? (typeof children === 'string' ? children : undefined)}
      className={cn(
        'break-words',
        lines === 1 ? 'line-clamp-1' : lines === 3 ? 'line-clamp-3' : 'line-clamp-2',
        className,
      )}
    >
      {children}
    </span>
  )
}

export interface CellButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  align?: 'start' | 'center' | 'end'
}

/** A clickable grid cell (a planning matrix cell or column header): fills the
 *  cell, no padding or radius of its own beyond a thin inset, always type="button". */
export const CellButton = React.forwardRef<HTMLButtonElement, CellButtonProps>(function CellButton(
  { align = 'center', className, type = 'button', ...props }, ref,
) {
  return (
    <button
      ref={ref}
      type={type}
      className={cn(
        'flex h-full w-full items-center gap-1 px-1.5 transition-colors duration-100',
        align === 'start' ? 'justify-start text-left' : align === 'end' ? 'justify-end text-right' : 'justify-center',
        'hover:bg-accent-soft hover:text-accent-fg focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-accent',
        'disabled:cursor-not-allowed disabled:opacity-50',
        className,
      )}
      {...props}
    />
  )
})

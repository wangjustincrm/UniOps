// F4 `ui` (FD-7 winner: React Aria Components, owner 2026-12-08). The only module that imports
// react-aria-components; the rest of the library and every app use these primitives. Styling: one static
// stylesheet (`styles.css`), no style injection; the two <style> elements React Aria may still create are allowed
// by their SHA-256 hashes in the deployment CSP (`csp.json`, DECISIONS row 58).
import { ChevronDown, ChevronUp } from 'lucide-react'
import type { ReactNode, Ref } from 'react'
import {
  Button as AriaButton, Cell, Column, Dialog as AriaDialog, FieldError, Heading, Input, Label, Link as AriaLink,
  Modal, ModalOverlay, Row, SearchField, Tab, TabList, TabPanel, Table, TableBody, TableHeader, Tabs as AriaTabs, Text,
  TextField as AriaTextField,
  type ButtonProps, type SortDescriptor,
} from 'react-aria-components'

export { RouterProvider } from 'react-aria-components'
export type { SortDescriptor }

export type ButtonVariant = 'primary' | 'secondary' | 'destructive' | 'ghost'

/** The shell's button (same variants and sizes as `@uniops/shell`), on React Aria's press handling. */
export function Button({ variant = 'primary', size = 'md', ...props }: ButtonProps & {
  variant?: ButtonVariant; size?: 'sm' | 'md' | 'icon' | 'icon-sm'; ref?: Ref<HTMLButtonElement> }) {
  const sz = size === 'md' ? '' : size === 'icon-sm' ? ' icon sm' : ` ${size}`
  return <AriaButton {...props} className={`button ${variant}${sz}`} />
}

/** A link; with `label` it is an icon link (the label names it, the children are the icon). */
export function Link({ href, children, label }: { href: string; children: ReactNode; label?: string }) {
  return label
    ? <AriaLink href={href} aria-label={label} className="icon-link">{children}</AriaLink>
    : <AriaLink href={href} className="link">{children}</AriaLink>
}

/** The star beside a required field's label. An input already says "required" itself (`aria-required`), so the star is
 *  for the eye only; a control without that attribute passes `text` for screen readers. */
export function RequiredMark({ text }: { text?: string }) {
  return (
    <>
      <span aria-hidden="true" className="required-mark"> *</span>
      {text ? <span className="visually-hidden"> {text}</span> : null}
    </>
  )
}

export interface TextFieldProps {
  readonly name: string
  readonly label: string
  readonly value: string
  readonly onChange: (v: string) => void
  readonly onBlur?: () => void
  readonly error?: string
  readonly isRequired?: boolean
  readonly isDisabled?: boolean
  readonly maxLength?: number
  readonly description?: string
  readonly inputRef?: Ref<HTMLInputElement>
  readonly autoFocus?: boolean
}

/** A text input with its label and an error line whose space is always reserved, so showing or clearing an
 *  error never moves what is below it (the spike's lost-click finding). Validation is ours (aria behaviour). */
export function TextField(p: TextFieldProps) {
  return (
    <AriaTextField name={p.name} value={p.value} onChange={p.onChange} onBlur={p.onBlur} isRequired={p.isRequired}
      isDisabled={p.isDisabled}
      isInvalid={Boolean(p.error)} validationBehavior="aria" maxLength={p.maxLength} autoFocus={p.autoFocus}
      className="field">
      <Label>{p.label}{p.isRequired ? <RequiredMark /> : null}</Label>
      <Input ref={p.inputRef} />
      {p.description ? <Text slot="description" className="field-help">{p.description}</Text> : null}
      <div className="field-error-slot"><FieldError>{p.error}</FieldError></div>
    </AriaTextField>
  )
}

/** A small labelled control for a filter bar: a choice (native select) or a date (native date input). Native, so the
 *  keyboard, the screen reader and the phone's own picker work without a library. */
export function ChoiceField({ id, label, value, options, onChange }: {
  readonly id: string; readonly label: string; readonly value: string
  readonly options: readonly { readonly value: string; readonly label: string }[]; readonly onChange: (v: string) => void }) {
  return (
    <div className="field compact">
      <label htmlFor={id}>{label}</label>
      <select id={id} value={value} onChange={(e) => onChange(e.target.value)}>
        {options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
      </select>
    </div>
  )
}

export function InputField({ id, label, value, type, onChange, inputMode }: {
  readonly id: string; readonly label: string; readonly value: string; readonly type: 'text' | 'date'
  readonly onChange: (v: string) => void; readonly inputMode?: 'decimal' | 'numeric' }) {
  return (
    <div className="field compact">
      <label htmlFor={id}>{label}</label>
      <input id={id} type={type} value={value} inputMode={inputMode} onChange={(e) => onChange(e.target.value)} />
    </div>
  )
}

export function Search({ label, value, onSubmit, autoFocus }: {
  label: string; value: string; onSubmit: (v: string) => void; autoFocus?: boolean }) {
  return (
    <SearchField aria-label={label} defaultValue={value} onSubmit={onSubmit} onClear={() => onSubmit('')}
      autoFocus={autoFocus} className="search">
      <Input placeholder={label} />
    </SearchField>
  )
}

export interface DialogProps {
  readonly title: string
  readonly isOpen: boolean
  readonly onOpenChange: (open: boolean) => void
  /** `wide` for a list inside the dialog. */
  readonly size?: 'form' | 'wide'
  readonly children: ReactNode
}

/** A modal dialog; focus moves in on open and back to the opener on every close path (React Aria). */
export function Dialog({ title, isOpen, onOpenChange, size = 'form', children }: DialogProps) {
  return (
    <ModalOverlay isOpen={isOpen} onOpenChange={onOpenChange} isDismissable className="modal-overlay">
      <Modal className={`modal ${size}`}>
        <AriaDialog className="dialog">
          <Heading slot="title" className="dialog-title">{title}</Heading>
          {children}
        </AriaDialog>
      </Modal>
    </ModalOverlay>
  )
}

export interface DataTableColumn<T> {
  readonly id: string
  readonly label: string
  readonly sortable: boolean
  readonly isRowHeader?: boolean
  /** `end` for numbers, so their digits line up. */
  readonly align?: 'start' | 'end'
  readonly render: (row: T) => ReactNode
}

export interface DataTableProps<T> {
  readonly label: string
  readonly columns: readonly DataTableColumn<T>[]
  readonly rows: readonly T[]
  readonly rowKey: (row: T) => string
  readonly sort?: SortDescriptor
  readonly onSortChange?: (s: SortDescriptor) => void
  /** With `onSelectRow`, a click (or Enter/Space) on a row selects it; `selectedKey` is marked `aria-selected`. */
  readonly selectedKey?: string | null
  readonly onSelectRow?: (row: T) => void
  readonly empty: ReactNode
}

/** The FD-7 winner's keyboard table (arrows, Home/End, cell navigation); sort through the header. When the
 *  table's own box is narrow, each row is drawn as a card with every column named (FE §4.5 "Mobile cards"): the same
 *  elements, roles and keys, so nothing is hidden on a phone. */
export function DataTable<T>(p: DataTableProps<T>) {
  const select = p.onSelectRow
  const cell = (c: DataTableColumn<T>) => (c.align === 'end' ? 'align-end' : '')
  return (
    <div className="table-box">
      <Table aria-label={p.label} sortDescriptor={p.sort} onSortChange={p.onSortChange}
        className={select ? 'table selectable' : 'table'}
        {...(select ? {
          selectionMode: 'single' as const, selectedKeys: p.selectedKey ? [p.selectedKey] : [],
          onSelectionChange: (keys: 'all' | Set<string | number>) => {
            // choosing the selected row again arrives as an empty set: that is still this row
            const key = keys === 'all' ? undefined : [...keys][0] ?? p.selectedKey
            const row = p.rows.find((r) => p.rowKey(r) === key)
            if (row) select(row)
          },
        } : {})}>
        <TableHeader>
          {p.columns.map((c) => (
            <Column key={c.id} id={c.id} isRowHeader={c.isRowHeader} allowsSorting={c.sortable} className={cell(c)}>
              {({ sortDirection }) => (
                <span className="column-head">
                  {c.label}
                  {sortDirection === 'ascending' ? <ChevronUp aria-hidden="true" className="sort-icon" />
                    : sortDirection === 'descending' ? <ChevronDown aria-hidden="true" className="sort-icon" /> : null}
                </span>
              )}
            </Column>
          ))}
        </TableHeader>
        <TableBody items={p.rows.map((r) => ({ id: p.rowKey(r), row: r }))} renderEmptyState={() => p.empty}>
          {(item) => (
            <Row id={item.id}>
              {p.columns.map((c) => <Cell key={c.id} className={cell(c)} data-label={c.label}>{c.render(item.row)}</Cell>)}
            </Row>
          )}
        </TableBody>
      </Table>
    </div>
  )
}

export function Notice({ tone, children }: { tone: 'info' | 'error' | 'success'; children: ReactNode }) {
  return <div role={tone === 'error' ? 'alert' : 'status'} className={`notice ${tone}`}>{children}</div>
}

export interface SheetProps {
  readonly isOpen: boolean
  readonly onOpenChange: (open: boolean) => void
  readonly children: ReactNode
}

/** A side sheet (the shell's Sheet): the record a list opened, beside the list; the whole screen on a phone. A modal
 *  dialog: focus moves in on open and back to the opener on close; its `SheetTitle` names it. */
export function Sheet({ isOpen, onOpenChange, children }: SheetProps) {
  return (
    <ModalOverlay isOpen={isOpen} onOpenChange={onOpenChange} isDismissable className="sheet-overlay">
      <Modal className="sheet">
        <AriaDialog className="sheet-dialog">{children}</AriaDialog>
      </Modal>
    </ModalOverlay>
  )
}

export function SheetTitle({ children }: { children: ReactNode }) {
  return <Heading slot="title" level={2} className="sheet-title">{children}</Heading>
}

export interface TabItem {
  readonly id: string
  readonly label: string
  readonly count?: number
  readonly render: () => ReactNode
}

/** Tabs (arrow keys between them); only the chosen tab's content is rendered. */
export function Tabs({ label, tabs, selected, onChange }: {
  readonly label: string; readonly tabs: readonly TabItem[]; readonly selected: string; readonly onChange: (id: string) => void }) {
  return (
    <AriaTabs selectedKey={selected} onSelectionChange={(k) => onChange(String(k))} className="tabs">
      <TabList aria-label={label} className="tab-list">
        {tabs.map((x) => (
          <Tab key={x.id} id={x.id} className="tab">
            {x.label}{x.count !== undefined ? <span className="tab-count">{x.count}</span> : null}
          </Tab>
        ))}
      </TabList>
      {tabs.map((x) => <TabPanel key={x.id} id={x.id} className="tab-panel">{x.render()}</TabPanel>)}
    </AriaTabs>
  )
}

export type FactTone = 'neutral' | 'info' | 'warning' | 'danger' | 'success'

export interface Fact {
  readonly label: string
  readonly value: ReactNode
  /** A second, smaller line (the currency, "of 480 ordered"). */
  readonly hint?: ReactNode
  readonly tone?: FactTone
}

/** A record's key numbers, as tiles. */
export function Facts({ label, facts }: { readonly label: string; readonly facts: readonly Fact[] }) {
  return (
    <dl className="facts" aria-label={label}>
      {facts.map((f) => (
        <div key={f.label} className={`fact ${f.tone ?? 'neutral'}`}>
          <dt>{f.label}</dt>
          <dd className="fact-value">{f.value}</dd>
          {f.hint ? <dd className="fact-hint">{f.hint}</dd> : null}
        </div>
      ))}
    </dl>
  )
}

/** A page's heading row: its title (and a line under it), its buttons at the end. */
export function PageHeader({ title, description, actions }: {
  readonly title: string; readonly description?: ReactNode; readonly actions?: ReactNode }) {
  return (
    <header className="page-header">
      <div>
        <h1>{title}</h1>
        {description ? <p className="page-description">{description}</p> : null}
      </div>
      {actions ? <div className="page-actions">{actions}</div> : null}
    </header>
  )
}

/** A link that opens something here (a list's record sheet) on a plain click or Enter, and is still a link for a new
 *  tab or a copied address. */
export function OpenLink({ href, onOpen, openKey, children }: {
  readonly href: string; readonly onOpen: () => void; readonly children: ReactNode
  /** Names the record, so focus can come back to this link when what it opened closes. */
  readonly openKey?: string }) {
  return (
    <a href={href} className="link" data-open-key={openKey} onClick={(e) => {
      if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return
      e.preventDefault()
      onOpen()
    }}>{children}</a>
  )
}

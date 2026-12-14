// F5 `RecordView`: one record in the standard record view (borrowed from today's Sales RecordSheet, the user's rule
// of 2026-11-03: a record's detail is a sheet its list opens). The same view serves two containers:
//
// - in a list's sheet (`RecordSheetHost`, given by `ListView`): its title names the sheet; previous / next row (also
//   J / K and Alt+↑ / Alt+↓), "Open as page" when the record has a page, close; the chosen tab is kept from record to
//   record;
// - on its own page (no host): the title is the page's heading.
//
// Under the header: the record's key facts as tiles, then its sections as tabs (rendered only when chosen). Loading
// shows a placeholder, a failure its text with Try again.
import { createContext, useContext, useState, type KeyboardEvent, type ReactNode } from 'react'
import { ChevronDown, ChevronUp, ExternalLink, RefreshCw, X } from 'lucide-react'

import { useT } from '../i18n/messages'
import { Button, Facts, Link, Notice, SheetTitle, Tabs, type Fact } from '../ui'

export interface RecordTab {
  readonly id: string
  /** Message key. */
  readonly label: string
  readonly count?: number
  readonly render: () => ReactNode
}

/** What a list gives the record it opened. */
export interface RecordSheetHost {
  readonly close: () => void
  readonly prev?: () => void
  readonly next?: () => void
  /** "3 of 25": the record's row on the list's page. */
  readonly position?: { readonly index: number; readonly total: number }
  /** The record's own page, when it has one. */
  readonly pageHref?: string
  readonly tab: string | undefined
  readonly onTabChange: (id: string) => void
}

export const RecordSheetHostContext = createContext<RecordSheetHost | null>(null)

export interface RecordViewProps {
  readonly title: string
  readonly subtitle?: ReactNode
  readonly facts?: readonly Fact[]
  /** The record's own buttons, beside its title. */
  readonly actions?: ReactNode
  readonly tabs: readonly RecordTab[]
  readonly loading?: boolean
  /** A failed read: its text is said, with Try again (`onRefresh`). */
  readonly error?: string | null
  readonly onRefresh?: () => void
  readonly refreshing?: boolean
}

const typing = (el: EventTarget | null) => {
  const e = el as HTMLElement | null
  return !!e && (e.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(e.tagName) || e.getAttribute('role') === 'combobox')
}

export function RecordView(props: RecordViewProps) {
  const t = useT()
  const host = useContext(RecordSheetHostContext)
  const [own, setOwn] = useState<string | undefined>(undefined)
  const chosen = host ? host.tab : own
  const tab = props.tabs.some((x) => x.id === chosen) ? chosen! : props.tabs[0]?.id
  const choose = (id: string) => (host ? host.onTabChange(id) : setOwn(id))
  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    // React bubbles through portals: a key in a dialog opened from this view is not for the view
    if (!host || !e.currentTarget.contains(e.target as Node) || typing(e.target) || e.ctrlKey || e.metaKey) return
    const back = e.key === 'k' || e.key === 'K' || (e.altKey && e.key === 'ArrowUp')
    const fwd = e.key === 'j' || e.key === 'J' || (e.altKey && e.key === 'ArrowDown')
    if (back && host.prev) { e.preventDefault(); host.prev() }
    if (fwd && host.next) { e.preventDefault(); host.next() }
  }
  const title = props.loading ? t('platform.list.loading') : props.title
  return (
    <div className={host ? 'record-view in-sheet' : 'record-view'} onKeyDown={onKeyDown}>
      <header className="record-header">
        <div className="record-title">
          {host ? <SheetTitle>{title}</SheetTitle> : <h1>{title}</h1>}
          {props.subtitle ? <div className="record-subtitle">{props.subtitle}</div> : null}
        </div>
        <div className="record-tools">
          {props.actions}
          {props.onRefresh ? (
            <Button variant="ghost" size="icon" aria-label={t('platform.list.refresh')} isDisabled={props.refreshing}
              onPress={props.onRefresh}><RefreshCw aria-hidden="true" className={props.refreshing ? 'icon spin' : 'icon'} /></Button>
          ) : null}
          {host ? (
            <>
              {host.position ? <span className="record-position">{t('platform.record.position', host.position)}</span> : null}
              <Button variant="ghost" size="icon" aria-label={t('platform.record.previous')} isDisabled={!host.prev}
                onPress={host.prev}><ChevronUp aria-hidden="true" className="icon" /></Button>
              <Button variant="ghost" size="icon" aria-label={t('platform.record.next')} isDisabled={!host.next}
                onPress={host.next}><ChevronDown aria-hidden="true" className="icon" /></Button>
              {host.pageHref ? (
                <Link href={host.pageHref} label={t('platform.record.open_page')}><ExternalLink aria-hidden="true" className="icon" /></Link>
              ) : null}
              <Button variant="ghost" size="icon" aria-label={t('platform.record.close')} onPress={host.close}>
                <X aria-hidden="true" className="icon" /></Button>
            </>
          ) : null}
        </div>
      </header>
      {props.error ? (
        <Notice tone="error">
          {props.error}
          {props.onRefresh ? <> <Button variant="secondary" size="sm" onPress={props.onRefresh}>{t('platform.record.retry')}</Button></> : null}
        </Notice>
      ) : props.loading ? (
        <div className="record-placeholder" aria-hidden="true" />
      ) : (
        <>
          {props.facts?.length ? <Facts label={t('platform.record.facts')} facts={props.facts} /> : null}
          {props.tabs.length ? (
            <Tabs label={props.title} selected={tab!} onChange={choose}
              tabs={props.tabs.map((x) => ({ id: x.id, label: t(x.label), count: x.count, render: x.render }))} />
          ) : null}
        </>
      )}
    </div>
  )
}

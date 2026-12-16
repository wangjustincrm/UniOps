import { useEffect, useRef } from 'react'
import { useNavigate } from 'react-router-dom'
import { X } from 'lucide-react'
import { useTabStore, useTabStoreApi } from './TabStoreContext'
import { resolveIcon } from '../lib/icon'
import { cn } from '../lib/cn'
import { useConfirmDialog } from '../ui/dialogs'

export function TabBar() {
  const tabs = useTabStore((s) => s.tabs)
  const activeKey = useTabStore((s) => s.activeKey)
  const api = useTabStoreApi()
  const navigate = useNavigate()
  const barRef = useRef<HTMLDivElement>(null)

  // The bar scrolls sideways with no scrollbar (ISS-0306 point 4: a 16 px
  // scrollbar appeared under the tabs). A mouse wheel only scrolls up/down, so
  // turn its vertical turn into a sideways scroll. Native listener: React's
  // onWheel is passive and cannot stop the page from scrolling as well.
  useEffect(() => {
    const bar = barRef.current
    if (!bar) return
    const onWheel = (e: WheelEvent) => {
      if (e.ctrlKey || Math.abs(e.deltaY) <= Math.abs(e.deltaX)) return
      if (bar.scrollWidth <= bar.clientWidth) return
      const step = e.deltaMode === 1 ? e.deltaY * 16 : e.deltaMode === 2 ? e.deltaY * bar.clientWidth : e.deltaY
      bar.scrollLeft += step
      e.preventDefault()
    }
    bar.addEventListener('wheel', onWheel, { passive: false })
    return () => bar.removeEventListener('wheel', onWheel)
  }, [])

  // With the scrollbar hidden, keep the active tab in view (a tab opened from a
  // page lands at the end of the bar, possibly off screen).
  useEffect(() => {
    const bar = barRef.current
    const tab = bar?.querySelector<HTMLElement>('[data-tab-active]')
    if (!bar || !tab) return
    const b = bar.getBoundingClientRect()
    const t = tab.getBoundingClientRect()
    const pad = 8
    if (t.left < b.left) bar.scrollLeft -= b.left - t.left + pad
    else if (t.right > b.right) bar.scrollLeft += t.right - b.right + pad
  }, [activeKey, tabs.length])

  const select = (key: string, path?: string) => {
    api.getState().setActive(key)
    if (path) navigate(path)
  }

  const closeNow = (key: string) => {
    api.getState().closeTab(key)
    // After close, sync the URL to whatever became active.
    const next = api.getState().tabs.find((t) => t.key === api.getState().activeKey)
    if (next?.path) navigate(next.path)
  }

  // An unsaved tab asks first, in the page (ISS-0339: no browser confirm()).
  const dlg = useConfirmDialog()
  const close = (e: React.MouseEvent, key: string) => {
    e.stopPropagation()
    const tab = api.getState().tabs.find((t) => t.key === key)
    if (tab?.dirty) {
      dlg.ask({
        title: 'Close tab',
        subtitle: tab.title,
        message: 'This tab has unsaved changes. Close anyway?',
        confirmLabel: 'Close tab',
        cancelLabel: 'Keep editing',
        onConfirm: () => closeNow(key),
      })
      return
    }
    closeNow(key)
  }

  return (
    <>
    {dlg.dialog}
    <div
      ref={barRef}
      className="flex h-10 shrink-0 items-stretch gap-1 overflow-x-auto overflow-y-hidden border-b border-line bg-surface px-2 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden print:hidden"
    >
      {tabs.map((t) => {
        const Icon = resolveIcon(t.icon)
        const active = t.key === activeKey
        return (
          <button
            key={t.key}
            onClick={() => select(t.key, t.path)}
            data-tab-active={active || undefined}
            className={cn(
              'group flex items-center gap-1.5 self-center rounded-md px-3 py-1.5 text-sm transition-colors',
              active
                ? 'bg-accent-soft text-accent-fg font-medium'
                : 'text-fg-secondary hover:bg-surface-subtle',
            )}
          >
            {Icon && <Icon className="h-3.5 w-3.5 shrink-0" />}
            <span className="max-w-[160px] truncate">{t.title}</span>
            {t.dirty && <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-warning-solid" />}
            {t.closable && (
              <span
                role="button"
                tabIndex={-1}
                aria-label={`Close ${t.title}`}
                onClick={(e) => close(e, t.key)}
                className="ml-1 rounded p-0.5 text-fg-muted opacity-60 hover:bg-surface-strong hover:text-fg-secondary group-hover:opacity-100"
              >
                <X className="h-3 w-3" />
              </span>
            )}
          </button>
        )
      })}
    </div>
    </>
  )
}

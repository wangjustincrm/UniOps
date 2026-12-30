/**
 * PortalChromeLayout (Finance) — content-only page container.
 *
 * In the standalone Finance app the sidebar/header/tabs come from the AppLayout
 * tab shell, so this no longer renders chrome. It keeps the same props the
 * finance/budget pages already pass (title/subtitle/headerActions/flushBody/
 * scrollableBody) and just lays out the page body, so those pages didn't need
 * editing during the Portal → Finance migration.
 */
import type { ReactNode } from 'react'
import { cn } from '@/lib/utils'
import { PageTitle, PageDescription } from '@uniops/shell'

interface PortalChromeLayoutProps {
  /** Ignored here — the tab shell tracks the active tab. Kept for call-site compat. */
  activeKey?: string
  title?: string
  subtitle?: string
  headerActions?: ReactNode
  children: ReactNode
  scrollableBody?: boolean
  flushBody?: boolean
}

export function PortalChromeLayout({
  title,
  subtitle,
  headerActions,
  children,
  flushBody = false,
}: PortalChromeLayoutProps) {
  // Full-bleed body (iframe pages) — no padding/max-width, fill the tab area.
  if (flushBody) {
    return <div className="h-full">{children}</div>
  }

  return (
    <div className="mx-auto max-w-[1440px] p-4 pb-[max(1rem,var(--assistant-clearance,0px))] md:p-6 md:pb-[max(1.5rem,var(--assistant-clearance,0px))]">
      {(title || headerActions) && (
        <div className="mb-4 flex items-start justify-between gap-4">
          <div className="min-w-0">
            {title && <PageTitle>{title}</PageTitle>}
            {subtitle && <PageDescription>{subtitle}</PageDescription>}
          </div>
          {headerActions && <div className={cn('flex shrink-0 items-center gap-2')}>{headerActions}</div>}
        </div>
      )}
      {children}
    </div>
  )
}

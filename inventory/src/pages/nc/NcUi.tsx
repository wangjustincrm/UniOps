// Small pieces the three NC tabs share: error box, empty row, material
// cell. (Sortable headers: SortTh from @uniops/shell.)
import { AlertTriangle } from 'lucide-react'
import { Td, Tr, ClampText, cardClass } from '@uniops/shell'
import { ApiError } from '@/lib/api'
import { cn } from '@/lib/utils'

export function ErrorBox({ error, fallback }: { error: unknown; fallback: string }) {
  // An empty table and a failed request must never look the same.
  const message = error instanceof ApiError || error instanceof Error ? error.message : fallback
  return (
    <p role="alert" className="flex items-start gap-1.5 rounded-md border border-danger-line bg-danger-soft px-3 py-2 text-xs text-danger-fg">
      <AlertTriangle aria-hidden className="mt-0.5 h-3.5 w-3.5 shrink-0" />
      {message || fallback}
    </p>
  )
}

export function EmptyRow({ cols, children }: { cols: number; children: React.ReactNode }) {
  return (
    <Tr>
      <Td align="center" colSpan={cols} className="text-sm text-fg-muted">{children}</Td>
    </Tr>
  )
}

export function MaterialCell({ code, name, missingLabel = '(material not in NC mirror)' }: {
  code: string | null
  name: string | null
  missingLabel?: string
}) {
  if (!code) return <span className="text-xs italic text-fg-muted">{name ?? missingLabel}</span>
  // At most two lines, full "code name" on hover (ISS-0322).
  return (
    <ClampText className="min-w-40" title={name ? `${code} ${name}` : code}>
      <span className="whitespace-nowrap font-mono text-xs">{code}</span>
      {name && <span className="ml-1.5 text-xs text-fg-muted">{name}</span>}
    </ClampText>
  )
}

export function Uom({ uom }: { uom: string | null }) {
  if (!uom) return null
  return <span className="ml-1 font-sans text-xs text-fg-muted">{uom}</span>
}

export const tableWrapCls = cn(cardClass({ inset: true }), 'overflow-x-auto')

/** Search-and-pick visitors from the registry.
 *
 * Supports multi-visitor visits: the first chosen visitor is the "primary"
 * (badge holder #1, the one shown in lists / used as the CFIA primary
 * row), the rest are companions. Both single- and multi-visitor flows go
 * through the same component — single visits leave `additional` empty.
 */
import { useState } from 'react'
import { Search, UserPlus, X } from 'lucide-react'
import { useVisitors, type Visitor } from '@/services/api'

import { Button, Input, MenuItem, Card, usePickerKeys } from '@uniops/shell'
interface Props {
  primary: Visitor | null
  additional: Visitor[]
  onChange: (primary: Visitor | null, additional: Visitor[]) => void
  onNew: () => void
}

export function VisitorSearch({ primary, additional, onChange, onNew }: Props) {
  const [query, setQuery] = useState('')
  // Escape hides the result list but keeps what was typed (Shell picker rule);
  // typing again or a click in the field shows it again.
  const [dismissed, setDismissed] = useState(false)
  const { data, isLoading, isFetching } = useVisitors(query)
  const items = data?.items ?? []

  const pickedIds = new Set<string>(
    [primary?.id, ...additional.map((v) => v.id)].filter(Boolean) as string[],
  )

  const addVisitor = (v: Visitor) => {
    if (pickedIds.has(v.id)) return
    if (!primary) {
      onChange(v, additional)
    } else {
      onChange(primary, [...additional, v])
    }
    setQuery('')
  }

  // Enter picks the highlighted visitor, arrows move it (ISS-0336). Visitors
  // already added are skipped; nothing is picked while the search is running.
  const pickable = items.filter((v) => !pickedIds.has(v.id))
  const keys = usePickerKeys(pickable, addVisitor, {
    open: query.length > 0 && !dismissed && !isFetching,
    onOpen: () => setDismissed(false),
    onClose: () => setDismissed(true),
  })

  const removeVisitor = (id: string) => {
    if (primary?.id === id) {
      // Promote the first companion to primary so the visit always has one.
      const [newPrimary, ...rest] = additional
      onChange(newPrimary ?? null, rest)
    } else {
      onChange(primary, additional.filter((v) => v.id !== id))
    }
  }

  return (
    <div>
      {/* Chosen visitors */}
      {primary && (
        <div className="mb-3 space-y-2">
          <VisitorChip
            visitor={primary}
            badgeLabel="PRIMARY"
            onRemove={() => removeVisitor(primary.id)}
          />
          {additional.map((v) => (
            <VisitorChip
              key={v.id}
              visitor={v}
              badgeLabel="COMPANION"
              onRemove={() => removeVisitor(v.id)}
            />
          ))}
        </div>
      )}

      {/* Search */}
      <label className="block text-sm font-medium text-fg-secondary">
        {primary
          ? 'Add another visitor (companion)'
          : 'Search visitor (name / company / email)'}
      </label>
      <div className="relative mt-1">
        <Search className="absolute left-2 top-2.5 h-4 w-4 text-fg-muted" />
        <Input
          type="text"
          value={query}
          onChange={(e) => { setQuery(e.target.value); setDismissed(false) }}
          onKeyDown={keys.onKeyDown}
          onClick={keys.onClick}
          placeholder="Start typing…"
          className="w-full pl-8 pr-3"
        />
      </div>

      {query.length > 0 && !dismissed && (
        <Card ref={keys.listRef} inset className="mt-2 max-h-64 overflow-y-auto">
          {isLoading && <p className="px-3 py-2 text-xs text-fg-muted">Searching…</p>}
          {!isLoading && items.length === 0 && (
            <div className="flex items-center justify-between px-3 py-2 text-xs">
              <span className="text-fg-muted">No visitors match — register a new one.</span>
              <Button size="xs"
                type="button"
                onClick={onNew}
                className="ml-2"
              >
                <UserPlus className="h-3 w-3" />
                New
              </Button>
            </div>
          )}
          {items.map((v) => {
            const already = pickedIds.has(v.id)
            return (
              <MenuItem
                key={v.id}
                disabled={already}
                active={!already && v === pickable[keys.active]}
                onClick={() => addVisitor(v)}
                className="block border-b border-line-subtle disabled:opacity-40 disabled:hover:bg-transparent"
              >
                <p className="font-medium text-fg">
                  {v.first_name} {v.last_name}
                  {already && <span className="ml-2 text-xs text-fg-muted">(already added)</span>}
                </p>
                <p className="text-xs text-fg-muted">
                  {v.company_name}{v.email ? ` · ${v.email}` : ''}
                </p>
              </MenuItem>
            )
          })}
        </Card>
      )}

      {query.length === 0 && (
        <Button variant="link"
          type="button"
          onClick={onNew}
          className="mt-2 text-sm"
        >
          <UserPlus className="h-4 w-4" />
          Register a new visitor
        </Button>
      )}
    </div>
  )
}

function VisitorChip({
  visitor, badgeLabel, onRemove,
}: {
  visitor: Visitor
  badgeLabel: string
  onRemove: () => void
}) {
  return (
    <div className="flex items-start justify-between gap-3 rounded-md border border-primary-200 bg-primary-50 p-3">
      <div className="min-w-0">
        <p className="text-xs font-medium text-primary-700">{badgeLabel}</p>
        <p className="mt-0.5 text-sm font-semibold text-fg">
          {visitor.first_name} {visitor.last_name}
        </p>
        <p className="text-xs text-fg-secondary">
          {visitor.company_name}
          {visitor.email ? ` · ${visitor.email}` : ''}
        </p>
      </div>
      <Button variant="ghost" size="icon-xs"
        type="button"
        onClick={onRemove}
        title="Remove visitor"
        aria-label="Remove visitor"
        className="shrink-0"
      >
        <X className="h-4 w-4" />
      </Button>
    </div>
  )
}

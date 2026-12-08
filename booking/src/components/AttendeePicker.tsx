/**
 * AttendeePicker — multi-select combobox for booking attendees.
 *
 * - 300ms debounced directory search
 * - Dropdown portaled to document.body (createPortal + fixed positioning)
 * - Outside-click closes (excludes both trigger and overlay refs)
 * - Selected users shown as removable chips
 * - Already-selected users excluded from results
 */
import { useState, useEffect, useRef, useCallback } from 'react'
import { createPortal } from 'react-dom'
import { Search, X, Loader2 } from 'lucide-react'
import { directoryService } from '@/services/api'
import type { DirectoryUserOut } from '@/lib/types'

import { Button, Input, MenuItem, usePickerKeys } from '@uniops/shell'
interface Props {
  value: DirectoryUserOut[]
  onChange: (users: DirectoryUserOut[])  => void
  /** User id to exclude from results (typically the organizer / current user). */
  excludeUserId?: string
}

export function AttendeePicker({ value, onChange, excludeUserId }: Props) {
  const [query, setQuery] = useState('')
  const [debouncedQuery, setDebouncedQuery] = useState('')
  const [results, setResults] = useState<DirectoryUserOut[]>([])
  const [loading, setLoading] = useState(false)
  const [open, setOpen] = useState(false)
  const [dropPos, setDropPos] = useState<{ top: number; left: number; width: number } | null>(null)

  const triggerRef = useRef<HTMLDivElement>(null)
  const overlayRef = useRef<HTMLDivElement>(null)
  const inputRef = useRef<HTMLInputElement>(null)

  // Debounce query by 300ms
  useEffect(() => {
    const t = setTimeout(() => setDebouncedQuery(query), 300)
    return () => clearTimeout(t)
  }, [query])

  // Fetch when debounced query changes (not on value change — chip removals must not
  // trigger redundant network calls; re-filtering is done client-side below).
  useEffect(() => {
    if (debouncedQuery.length < 2) {
      setResults([])
      return
    }
    let cancelled = false
    setLoading(true)
    directoryService.search(debouncedQuery).then((data) => {
      if (!cancelled) {
        const selectedIds = new Set(value.map((u) => u.id))
        setResults(
          data.filter((u) => !selectedIds.has(u.id) && u.id !== excludeUserId),
        )
        setLoading(false)
      }
    }).catch(() => {
      if (!cancelled) setLoading(false)
    })
    return () => { cancelled = true }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [debouncedQuery])

  // Re-filter fetched results client-side when selected set changes (no network call).
  useEffect(() => {
    setResults((prev) => {
      const selectedIds = new Set(value.map((u) => u.id))
      return prev.filter((u) => !selectedIds.has(u.id) && u.id !== excludeUserId)
    })
  }, [value, excludeUserId])

  // Compute and update dropdown position using viewport-relative coords.
  // getBoundingClientRect() already returns viewport coords; position:fixed needs those
  // directly — no scrollY/scrollX offset required or desired.
  const updatePos = useCallback(() => {
    if (!triggerRef.current) return
    const rect = triggerRef.current.getBoundingClientRect()
    setDropPos({
      top:   rect.bottom + 4,
      left:  rect.left,
      width: rect.width,
    })
  }, [])

  // Open dropdown when query becomes active
  useEffect(() => {
    if (debouncedQuery.length >= 2) {
      updatePos()
      setOpen(true)
    } else {
      setOpen(false)
    }
  }, [debouncedQuery, updatePos])

  // Reposition on scroll / resize
  useEffect(() => {
    if (!open) return
    window.addEventListener('scroll', updatePos, true)
    window.addEventListener('resize', updatePos)
    return () => {
      window.removeEventListener('scroll', updatePos, true)
      window.removeEventListener('resize', updatePos)
    }
  }, [open, updatePos])

  // Outside-click closes, excluding trigger + overlay refs
  useEffect(() => {
    if (!open) return
    const handler = (e: MouseEvent) => {
      const target = e.target as Node
      if (triggerRef.current?.contains(target)) return
      if (overlayRef.current?.contains(target)) return
      setOpen(false)
    }
    document.addEventListener('mousedown', handler)
    return () => document.removeEventListener('mousedown', handler)
  }, [open])

  function select(user: DirectoryUserOut) {
    onChange([...value, user])
    setQuery('')
    setDebouncedQuery('')
    setResults([])
    setOpen(false)
    inputRef.current?.focus()
  }

  function remove(id: string) {
    onChange(value.filter((u) => u.id !== id))
  }

  // Enter picks the highlighted match, arrows move it (ISS-0336). Not while a
  // search is still running: the list would still be the last query's.
  const keys = usePickerKeys(results, select, {
    open: open && !!dropPos && !loading && query === debouncedQuery,
    onOpen: () => { if (debouncedQuery.length >= 2) { updatePos(); setOpen(true) } },
    onClose: () => setOpen(false),
  })

  const dropdown = open && dropPos ? createPortal(
    <div
      ref={(el) => { overlayRef.current = el; keys.listRef.current = el }}
      className="z-[9999] overflow-hidden rounded-lg border border-line bg-surface shadow-lg"
      style={{
        position: 'fixed',
        top:   dropPos.top,
        left:  dropPos.left,
        width: dropPos.width,
        maxHeight: 240,
        overflowY: 'auto',
      }}
    >
      {loading && (
        <div className="flex items-center gap-2 px-3 py-2 text-xs text-fg-muted">
          <Loader2 className="h-3 w-3 animate-spin" />
          Searching…
        </div>
      )}
      {!loading && results.length === 0 && debouncedQuery.length >= 2 && (
        <p className="px-3 py-2 text-xs text-fg-muted">No matches.</p>
      )}
      {results.map((u, i) => (
        <MenuItem
          key={u.id}
          active={i === keys.active}
          onMouseDown={(e) => e.preventDefault()} // prevent blur before click
          onClick={() => select(u)}
          className="block border-b border-line-subtle last:border-0"
        >
          <p className="text-sm font-medium text-fg">{u.full_name}</p>
          <p className="text-xs text-fg-muted">{u.email}</p>
        </MenuItem>
      ))}
    </div>,
    document.body,
  ) : null

  return (
    <div>
      {/* Selected chips */}
      {value.length > 0 && (
        <div className="mb-2 flex flex-wrap gap-1.5">
          {value.map((u) => (
            <span data-chip
              key={u.id}
              className="inline-flex items-center gap-1 rounded-full bg-primary-700/10 px-2.5 py-0.5 text-xs font-medium text-primary-700"
            >
              {u.full_name}
              <Button variant="ghost" size="icon-xs"
                type="button"
                onClick={() => remove(u.id)}
                className="ml-0.5"
                aria-label={`Remove ${u.full_name}`}
              >
                <X className="h-3 w-3" />
              </Button>
            </span>
          ))}
        </div>
      )}

      {/* Search input */}
      <div ref={triggerRef} className="relative">
        <Search className="absolute left-2.5 top-1/2 -translate-y-1/2 h-4 w-4 text-fg-muted pointer-events-none" />
        <Input
          ref={inputRef}
          type="text"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={keys.onKeyDown}
          onClick={keys.onClick}
          onFocus={() => { if (debouncedQuery.length >= 2) { updatePos(); setOpen(true) } }}
          placeholder={value.length > 0 ? 'Add more attendees…' : 'Search by name or email…'}
          className="pl-8 pr-3"
        />
      </div>

      {dropdown}
    </div>
  )
}

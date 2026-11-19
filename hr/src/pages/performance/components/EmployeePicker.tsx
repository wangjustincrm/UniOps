import { useEffect, useState } from 'react'
import { Input } from '@uniops/shell'
import { type EmployeeHit, searchEmployees } from '@/lib/performance'

/** Search Staff by name or number and pick one (HR only; hr-api checks). */
export function EmployeePicker({ value, onChange, placeholder = 'Search name or employee number' }: {
  value: EmployeeHit | null
  onChange: (e: EmployeeHit | null) => void
  placeholder?: string
}) {
  const [text, setText] = useState('')
  const [hits, setHits] = useState<EmployeeHit[]>([])
  const [open, setOpen] = useState(false)

  useEffect(() => {
    const q = text.trim()
    if (!q || value) { setHits([]); return }
    const t = setTimeout(() => {
      searchEmployees(q).then((r) => { setHits(r.items); setOpen(true) }).catch(() => setHits([]))
    }, 250)
    return () => clearTimeout(t)
  }, [text, value])

  if (value) {
    return (
      <div className="flex items-center justify-between rounded-lg border border-line bg-surface px-3 py-2 text-sm">
        <span><span className="font-medium text-fg">{value.name}</span>
          <span className="text-fg-muted"> · {value.employee_number} · {value.job_title ?? '—'}</span></span>
        <button type="button" className="text-xs text-primary-700 hover:underline" onClick={() => { onChange(null); setText('') }}>Change</button>
      </div>
    )
  }
  return (
    <div className="relative">
      <Input className="w-full" placeholder={placeholder} value={text} onChange={(e) => setText(e.target.value)}
        onFocus={() => setOpen(true)} onBlur={() => setTimeout(() => setOpen(false), 150)} />
      {open && hits.length > 0 && (
        <ul className="absolute z-20 mt-1 max-h-64 w-full overflow-auto rounded-lg border border-line bg-surface shadow-lg">
          {hits.map((h) => (
            <li key={h.id}>
              <button type="button" className="block w-full px-3 py-2 text-left text-sm hover:bg-surface-subtle"
                onMouseDown={(e) => e.preventDefault()} onClick={() => { onChange(h); setOpen(false) }}>
                <span className="font-medium text-fg">{h.name}</span>
                <span className="text-fg-muted"> · {h.employee_number} · {h.job_title ?? '—'} · {h.department ?? '—'}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

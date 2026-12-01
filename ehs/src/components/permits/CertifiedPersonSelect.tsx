/**
 * Picking somebody for a role on a paper permit.
 *
 * ★ HSE (round 18): "Staff picker limited to certified people." Only
 * employees whose certificates for this role are valid today are offered — the
 * server decides who that is (/permit-staff) and refuses anybody else anyway.
 * A typed-in name is not offered: a certificate cannot be checked against a
 * name nobody can look up.
 */
import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api } from '@/lib/api'
import { formatDate } from '@/lib/formatDate'
import { inputClass } from '@/components/ui'
import type { Cert } from './paper'

export interface StaffPick { userId: string; name: string }

interface Staff { user_id: string; full_name: string; department_name: string | null; certs: Cert[] }

export function CertifiedPersonSelect({ form, capacity, value, onChange, label }: {
  form: 'cs' | 'loto'
  capacity: string
  value: StaffPick | null
  onChange: (next: StaffPick | null) => void
  label: string
}) {
  const [search, setSearch] = useState('')
  const staff = useQuery({
    queryKey: ['permit-staff', form, capacity, search],
    queryFn: () => api.get<Staff[]>(
      `/api/v1/permit-staff?form=${form}&capacity=${encodeURIComponent(capacity)}`
      + (search.trim() ? `&search=${encodeURIComponent(search.trim())}` : '')),
    enabled: Boolean(capacity),
    staleTime: 60_000,
  })
  const people = staff.data ?? []
  const picked = people.find((p) => p.user_id === value?.userId)
  return (
    <div className="flex flex-col gap-1">
      <input className={inputClass} value={search} aria-label={`Search for the ${label}`}
             placeholder="Search by name" onChange={(e) => setSearch(e.target.value)} />
      <select className={inputClass} aria-label={label} value={value?.userId ?? ''}
              onChange={(e) => {
                const p = people.find((x) => x.user_id === e.target.value)
                onChange(p ? { userId: p.user_id, name: p.full_name } : null)
              }}>
        <option value="">
          {staff.isPending ? 'Loading…' : people.length ? 'Select…'
            : 'Nobody with valid certificates for this role'}
        </option>
        {value && !picked && <option value={value.userId}>{value.name}</option>}
        {people.map((p) => (
          <option key={p.user_id} value={p.user_id}>
            {p.full_name}{p.department_name ? ` · ${p.department_name}` : ''}
          </option>
        ))}
      </select>
      {picked && (
        <span className="text-xs text-neutral-500">
          {picked.certs.map((c) => `${c.label}${c.expires_on ? ` to ${formatDate(c.expires_on)}` : ''}`)
            .join(' · ')}
        </span>
      )}
    </div>
  )
}

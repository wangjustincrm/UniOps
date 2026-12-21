import { useState } from 'react'
import { Autocomplete } from '../primitives/Autocomplete'
import type { ComboOption } from '../primitives/Combobox'
import { Hint } from '../primitives/Text'
import type { QuerySpec } from '../resource/querySpec'
import type { IdentityClient } from './client'

const SHOWN = 50
const people = (search: string): QuerySpec => ({ page: 1, pageSize: SHOWN, search: search || undefined, sort: [{ field: 'display_name' }],
  filters: [{ field: 'active', op: 'eq', value: 'true' }] })

/** One active person, found by the server's search: every one of them can be chosen, however many there are. Where the
 *  opened list holds only the first ones it says so. */
export function PersonPicker({ client, value, onChange, label = 'Person', placeholder = 'Choose a person…', exclude }: {
  client: IdentityClient; value: ComboOption | null; onChange: (person: ComboOption | null) => void
  label?: string; placeholder?: string
  /** People not offered (a unit's members, when adding one). */
  exclude?: (id: number) => boolean
}) {
  const [more, setMore] = useState(false)
  const find = async (typed: string): Promise<ComboOption[]> => {
    const page = await client.users.list(people(typed))
    if (!typed) setMore(page.total > page.items.length)
    return page.items.filter((p) => !exclude?.(p.id)).map((p) => ({ value: String(p.id), label: p.display_name, hint: p.login }))
  }
  return (
    <div className="flex max-w-full flex-col gap-1">
      <div className="w-72 max-w-full">
        <Autocomplete aria-label={label} value={value?.value ?? null} selectedLabel={value?.label} placeholder={placeholder}
          emptyText="Nobody by that name" loadOptions={find} onChange={(v, o) => onChange(v === null ? null : o ?? { value: v, label: v })} />
      </div>
      {more && <Hint as="p">Showing the first {SHOWN}: type to find others.</Hint>}
    </div>
  )
}

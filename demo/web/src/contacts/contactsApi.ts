import { createResourceClient } from '@uniops/base-ui'
import { api } from '../api'

// Mirrors demo_app/contacts/schemas.py.
export interface ContactRead {
  id: number
  name: string
  email: string
  phone: string | null
  company: string | null
  city: string | null
  /** Lead, Active or Archived: changed by its workflow's steps only (ContactStatus). */
  status: string
  /** Whether the record is in use ("Enabled"): another fact than the status. */
  active: boolean
  /** Who owns it and the organization unit it is filed to (P1.2: what data access goes by). */
  owner_name: string | null
  org_unit_name: string | null
  version: number
  created_at: string
  created_by_name: string
  updated_at: string | null
  updated_by_name: string | null
}
type Editable = 'name' | 'email' | 'phone' | 'company' | 'city' | 'active'
export type ContactCreate = Pick<ContactRead, Editable>
export type ContactUpdate = Pick<ContactRead, Editable>

export const contactsClient = createResourceClient<ContactRead, ContactCreate, ContactUpdate>(api, '/contacts')

/** Whom a contact may be given to (GET /contact-owners, contacts.manage): active people by name, for Set owner. */
export const findOwners = async (q: string) =>
  (await api.get<{ user_id: string; name: string }[]>(`/contact-owners?q=${encodeURIComponent(q)}`))
    .map((p) => ({ value: p.user_id, label: p.name }))

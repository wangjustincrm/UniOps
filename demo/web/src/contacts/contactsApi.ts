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
  active: boolean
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

// F5 `ListPage`: a resource's main page: its heading, its list, and a "new" button with the form in a dialog for who
// may create (a read-only resource passes no form). A page that needs more writes its own from the same parts.
import { useState, type Attributes } from 'react'

import { RecordForm, type FormDef } from '../form/RecordForm'
import { useT } from '../i18n/messages'
import { useHolds } from '../session/session'
import { Button, Dialog } from '../ui'
import { ListView, type ListViewProps } from './ListView'
import type { ListPlacement } from './placement'

export type ListPageProps<TRecord> = { readonly placement: ListPlacement<TRecord> } & ({
  readonly form: FormDef<TRecord>
  /** Message key of the button and its dialog. */
  readonly newLabel: string
  readonly onCreated: (record: TRecord) => void
} | { readonly form?: undefined; readonly newLabel?: undefined; readonly onCreated?: undefined })

export function ListPage<TRecord>({ placement, form, newLabel, onCreated }: ListPageProps<TRecord>) {
  const t = useT()
  const { resource } = placement.list
  const create = resource.operations.create
  const holds = useHolds()
  const [open, setOpen] = useState(false)
  const label = t(resource.labelPlural)
  const list = { placement, label, toolbar: form && create && holds(create.permission)
    ? <Button onPress={() => setOpen(true)}>{t(newLabel)}</Button> : null } as Attributes & ListViewProps<TRecord>
  return (
    <>
      <h1>{label}</h1>
      <ListView<TRecord> {...list} />
      {form ? (
        <Dialog title={t(newLabel)} isOpen={open} onOpenChange={setOpen}>
          <RecordForm form={form} mode="create" autoFocus onCancel={() => setOpen(false)}
            onSaved={(saved) => { setOpen(false); onCreated(saved) }} />
        </Dialog>
      ) : null}
    </>
  )
}

import { useContext, useState, type ReactNode } from 'react'
import type { FieldValues } from 'react-hook-form'
import type { z } from 'zod'
import type { ColumnDef } from '../primitives/DataTable'
import { Dialog } from '../primitives/Dialog'
import { FilePicker } from '../primitives/FilePicker'
import { Info, Upload } from 'lucide-react'

import { ActionButton } from './ActionButton'
import { ConfirmAction } from './ConfirmAction'
import { ListPage } from './ListPage'
import { RecordFilesTab } from './RecordFilesTab'
import { FileViewer, type FileSource } from './FileViewer'
import { useQueryClient } from '@tanstack/react-query'
import { historyValues, RecordHistory } from './RecordHistory'
import { useListMeta } from '../resource/listMeta'
import { SchemaForm, type FieldSpec, type SchemaFormProps } from './SchemaForm'
import { useNotices } from './notices'
import { useCrudResource } from '../resource/useCrudResource'
import { requestOpen } from '../resource/viewRequests'
import type { ImportReport, ResourceClient } from '../resource/ResourceClient'
import { useCan } from './permissions'
import type { RecordAction } from './recordActions'
import { createNoticeStore } from './notices'
import { errorText } from '../resource/businessError'
import { RecordSheet, type RecordFact, type RecordMenuItem, type RecordTab } from './RecordSheet'
import { RecordContainerContext, type RecordKey } from './recordNav'
import { Button } from '../primitives/shell'
import { Mark } from '../primitives/Mark'
import { Callout } from '../primitives/Callout'
import { useLookup } from './useRecord'
import { withFieldLevels } from './fieldAccess'
import { useWithheldSince } from './withheldChange'
import { DisabledReason } from '../help'

interface Row {
  id: number
  version?: number
  active?: boolean
}

export interface CrudPageProps<T extends Row, TCreate, TUpdate> {
  title: string
  /** One record's name in sheet titles ("New partner"); defaults to `title`. */
  singular?: string
  client: ResourceClient<T, TCreate, TUpdate>
  columns: ColumnDef<T, unknown>[]
  writePermission: string
  createSchema: z.ZodType<FieldValues, FieldValues>
  updateSchema: z.ZodType<FieldValues, FieldValues>
  fields: FieldSpec[]
  /** The record's Details form, when it shows fewer fields than New (the rest are on tabs of their own);
   *  a function where a field depends on the record (the names of what it already holds). */
  editFields?: FieldSpec[] | ((row: T) => FieldSpec[])
  /** Fields that may not change after creation are shown read-only on edit. */
  immutableOnEdit?: string[]
  emptyValues: Record<string, unknown>
  toFormValues: (row: T) => Record<string, unknown>
  csvImport?: boolean
  errorMessages?: Record<string, string>
  /** Field names in the server's refusals → the words the form uses (a CSV row keeps the file's column name). */
  fieldLabels?: Record<string, string>
  /** The record's sheet: its title (default "<singular> #id"), subtitle and key facts. */
  recordTitle?: (row: T) => string
  recordSubtitle?: (row: T) => ReactNode
  recordFacts?: (row: T) => RecordFact[]
  /** The sheet's tabs, given "Details" (the form). Default [details]; the record's History comes last where the list has one. */
  detailTabs?: (row: T, details: RecordTab) => RecordTab[]
  /** Buttons in the record sheet's header. */
  recordActions?: (row: T) => ReactNode
  /** The list's record actions (defineActions; ListPage `actions`): 'bulk' ones on selected rows (UX round 4 M6). */
  actions?: RecordAction<T & { version: number }>[]
  /** Further items in the record sheet's "⋯" (after Deactivate): e.g. "Who can see this?". */
  recordMore?: (row: T) => RecordMenuItem[]
  /** The record, when its type has a page of its own (RecordSheet `record`): Open in its tab, Copy link. */
  recordKey?: (row: T) => RecordKey
  /** The record's own view, in place of the form sheet (an item: its facts, its lists, Edit behind a button) — in the
   *  list's sheet and in the record's tab alike. With CrudEditForm for its form. */
  renderRecord?: (row: T, close: () => void) => ReactNode
  /** The record sheet's size (default md): wider when its facts need the room. */
  detailSize?: 'md' | 'lg' | 'xl'
  /** After New: the new record opens in its sheet on this tab (otherwise the list just shows it). */
  openAfterCreate?: string
  /** Each row's own actions (e.g. RowActions icons); never open the row. */
  rowActions?: (row: T) => ReactNode
  /** Shown between the header and the list (e.g. a related setting). */
  notice?: ReactNode
  /** The New and Export buttons' icons: default the platform's (actionIcons.ts); a list's own only by these. */
  createIcon?: ReactNode | false
  exportIcon?: ReactNode
  /** The word for deactivating a record (its menu item, confirm title and button): default "Deactivate"; roles say
   *  "Retire". */
  deactivateLabel?: string
  /** The badge of a record that is off: default "Inactive"; where "active" means something else there, "Disabled". */
  inactiveLabel?: string
}

const fieldsOfRecord = <T, >(props: { fields: FieldSpec[]; editFields?: FieldSpec[] | ((row: T) => FieldSpec[]) }, row: T): FieldSpec[] =>
  (typeof props.editFields === 'function' ? props.editFields(row) : props.editFields) ?? props.fields

/** List + create/edit form + deactivate + CSV import with a dry-run preview,
 *  for one config table served by the back end's resource_router — a ListPage
 *  whose detail is the record's form. A user without the write permission
 *  opens a record read-only (no save, no deactivate). */
export function CrudPage<T extends Row, TCreate, TUpdate>(props: CrudPageProps<T, TCreate, TUpdate>) {
  const { client, writePermission } = props
  const { create, update, deactivate, refresh } = useCrudResource(client)
  const canWrite = useCan(writePermission)
  const meta = useListMeta(client).data
  // Field access (P1.4): a required field this person may not set means no New for them — said on the button.
  const createRefused = meta?.capabilities?.create?.allowed === false ? meta.capabilities.create.reason : null
  // Import can still change existing records in the columns this person may set (UX round 3 M1): it stays enabled and
  // says up front, beside the button, which columns they cannot set and why — the same reasons as New and the form.
  const locked = props.fields.filter((f) => { const lv = meta?.field_access?.[f.name]?.level; return lv === 'read_only' || lv === 'masked' })
  // One or two sentences: "You can update existing contacts. Rows that add a new contact or change Email will be
  // refused (your role gives Email read-only)."
  const what = [createRefused ? `add a new ${props.singular ?? props.title}` : '', locked.length ? `change ${locked.map((f) => f.label).join(' or ')}` : ''].filter(Boolean)
  const gives = locked.map((f) => `${f.label} ${meta?.field_access?.[f.name]?.level === 'masked' ? 'masked' : 'read-only'}`).join(', ')
  const importLimits = what.length ? [
    createRefused ? `You can update existing ${props.title.toLowerCase()}.` : '',
    `Rows that ${what.join(' or ')} will be refused${locked.length ? ` (your role gives ${gives})` : `: ${createRefused}`}.`,
  ].filter(Boolean).join(' ') : null
  const [preview, setPreview] = useState<{ file: File; report: ImportReport } | null>(null)
  // The list's status row: import and export say there what they did.
  const [notices] = useState(createNoticeStore)
  const failed = (what: string, e: unknown) => notices.notify({ key: 'csv', tone: 'error', text: `${what} failed: ${errorText(e, props.errorMessages)}` })
  const singular = props.singular ?? props.title

  const pickFile = async (file: File | undefined) => {
    if (!file) return
    notices.clear('csv')
    try {
      setPreview({ file, report: await client.importCsv(file, true) })
    } catch (e) {
      failed('Import', e)
    }
  }

  return (
    <ListPage<T>
      resource={client}
      title={props.title}
      actions={props.actions}
      recordName={props.recordTitle}
      columns={props.columns}
      rowRecord={props.recordKey}
      rowActions={props.rowActions}
      errorMessages={props.errorMessages}
      notice={props.notice}
      notices={notices}
      exportIcon={props.exportIcon}
      // UX round 3 M2: "All fields" carries the row version, "Visible columns" does not — said where one chooses
      exportHint={props.csvImport ? 'Planning to edit and import back? Use All fields.' : undefined}
      detailSize={props.detailSize ?? 'md'}
      renderDetail={(row, close) => props.renderRecord ? props.renderRecord(row, close) : (
        <RecordForm row={row} close={close} canWrite={canWrite} props={props}
          save={(values, version) => update.mutateAsync({ id: row.id, data: values as Partial<TUpdate>, version })}
          deactivate={() => deactivate.mutateAsync(row.id)} />
      )}
      toolbar={() => (
        <>
          {props.csvImport && canWrite && (
            <FilePicker accept=".csv,text/csv" label="CSV file" onFile={pickFile} icon={<Upload className="h-4 w-4" />}>Import CSV</FilePicker>
          )}
          {props.csvImport && canWrite && importLimits && (
            <DisabledReason hint title="Import CSV" reason={importLimits}>
              <button type="button" aria-label="Import CSV: what you cannot set"
                className="inline-flex h-8 w-8 items-center justify-center rounded-lg text-neutral-600 hover:bg-neutral-100">
                <Info aria-hidden className="h-4 w-4" />
              </button>
            </DisabledReason>
          )}
        </>
      )}
      create={{
        label: 'New', permission: writePermission, title: `New ${singular}`, icon: props.createIcon,
        disabledReason: createRefused,
        render: (done, cancel) => (
          <SchemaForm
            key="new"
            schema={props.createSchema}
            fields={withFieldLevels(props.fields, meta?.field_access)}
            defaultValues={props.emptyValues}
            errorMessages={props.errorMessages}
            fieldLabels={props.fieldLabels}
            onCancel={cancel}
            onSubmit={async (values) => {
              const created = await create.mutateAsync(values as TCreate)
              done(created)
              if (props.openAfterCreate) requestOpen(client.basePath, created.id, props.openAfterCreate)
            }}
          />
        ),
      }}
    >
      {() => (
        <>
          <Dialog
            open={preview !== null}
            onOpenChange={(o) => { if (!o) setPreview(null) }}
            title="Import preview"
            description={preview?.file.name}
            className="max-w-2xl"
            footer={
              <>
                <Button variant="secondary" onClick={() => setPreview(null)}>Cancel</Button>
                <ActionButton
                  permission={writePermission}
                  disabled={!preview?.report.ok}
                  onAction={async () => {
                    if (!preview) return
                    try {
                      const done = await client.importCsv(preview.file, false)
                      setPreview(done.ok ? null : { ...preview, report: done })
                      if (done.ok) {
                        await refresh()
                        notices.notify({ key: 'csv', tone: 'success',
                          text: `Imported ${preview.file.name}: ${done.counts.create} new · ${done.counts.update} changed · ${done.counts.unchanged} unchanged` })
                      }
                    } catch (e) {
                      failed('Import', e)
                      setPreview(null)
                    }
                  }}
                >
                  Import
                </ActionButton>
              </>
            }
          >
            {preview && <ImportSummary report={preview.report} />}
          </Dialog>
        </>
      )}
    </ListPage>
  )
}

/** An existing record in its RecordSheet: the form (read-only without the
 *  write permission) as "Details", the page's own tabs, Deactivate in "More". */
/** One record of a CrudPage outside its list (its own tab, RecordContainerContext): the same view as the list's
 *  sheet — the form, the page's tabs, History, Deactivate. */
export function CrudRecord<T extends Row, TCreate, TUpdate>({ row, close, props }: { row: T; close: () => void; props: CrudPageProps<T, TCreate, TUpdate> }) {
  const { update, deactivate } = useCrudResource(props.client)
  const canWrite = useCan(props.writePermission)
  if (props.renderRecord) return <>{props.renderRecord(row, close)}</>
  return (
    <RecordForm row={row} close={close} canWrite={canWrite} props={props}
      save={(values, version) => update.mutateAsync({ id: row.id, data: values as Partial<TUpdate>, version })}
      deactivate={() => deactivate.mutateAsync(row.id)} />
  )
}

/** A CrudPage record's edit form on its own (a record view that shows its facts first and the form behind "Edit"):
 *  the same fields, rules and save as the list's sheet; `done` after a save or Cancel. */
export function CrudEditForm<T extends Row, TCreate, TUpdate>({ row, props, done }: { row: T; props: CrudPageProps<T, TCreate, TUpdate>; done: () => void }) {
  const { update } = useCrudResource(props.client)
  const meta = useListMeta(props.client).data
  const levels = meta?.field_access
  const withheldSince = useWithheldSince(props.client, row, levels, meta)
  const fields = withFieldLevels(fieldsOfRecord(props, row).map((f) => (props.immutableOnEdit?.includes(f.name) ? { ...f, readOnly: true } : f)), levels)
  return (
    <SchemaForm schema={props.updateSchema} fields={fields} defaultValues={props.toFormValues(row)} version={row.version ?? undefined}
      withheldSince={withheldSince} changesOnly errorMessages={props.errorMessages} fieldLabels={props.fieldLabels} onCancel={done} done="Saved"
      onSubmit={async (values, edit) => {
        const saved = await update.mutateAsync({ id: row.id, data: values as Partial<TUpdate>, version: edit.version })
        done()
        return saved
      }} />
  )
}

/** The record's edit form, inside its sheet: a save keeps the record open, says "Saved" in the
 *  sheet's status row, and the form stands on what was saved and its new version (SchemaForm),
 *  so what was saved is what it shows — no page refresh, no "discard?" (user 2026-11-12). */
function SavingForm({ save, onCancel, form }: {
  save: (values: Record<string, unknown>, version: number | undefined) => Promise<unknown>
  onCancel?: () => void
  form: Pick<SchemaFormProps, 'version' | 'withheldSince' | 'schema' | 'fields' | 'defaultValues' | 'readOnly' | 'errorMessages' | 'fieldLabels'>
}) {
  const notices = useNotices()
  return (
    <SchemaForm {...form} changesOnly onCancel={onCancel}
      onSubmit={async (values, edit) => {
        const saved = await save(values, edit.version)
        notices.notify({ key: 'saved', tone: 'success', text: 'Saved' })
        return saved  // its version: the form stands on it from now
      }} />
  )
}

function RecordForm<T extends Row, TCreate, TUpdate>({ row, close, canWrite, props, save, deactivate }: {
  row: T
  close: () => void
  canWrite: boolean
  props: CrudPageProps<T, TCreate, TUpdate>
  /** With the version the edit started from (useEditVersion), never the row's latest. */
  save: (values: Record<string, unknown>, version: number | undefined) => Promise<unknown>
  deactivate: () => Promise<unknown>
}) {
  const [confirm, setConfirm] = useState(false)
  const [printing, setPrinting] = useState<FileSource | null>(null)
  const qc = useQueryClient()
  const inTab = useContext(RecordContainerContext) !== null  // its own tab: no Cancel that would close it
  const meta = useListMeta(props.client).data
  const kept = meta?.capabilities?.history
  const ownFields = fieldsOfRecord(props, row).map((f) => (props.immutableOnEdit?.includes(f.name) ? { ...f, readOnly: true } : f))
  const singular = props.singular ?? props.title
  const deactivateLabel = props.deactivateLabel ?? 'Deactivate'
  // What the server says this person may do to this row (its data rules too): read-only with the reason, before any
  // typing, rather than a refusal on Save. Unknown (no answer yet, or none): the operations still decide on Save.
  const allowed = useLookup(canWrite && props.client.allowed ? ['record-allowed', props.client.basePath, row.id, row.version ?? null] : null,
    () => props.client.allowed!(row.id), { retry: false, errors: 'inline' })
  const writeDenied = allowed.data?.write.allowed === false ? allowed.data.write.reason ?? 'You may not change this record.' : null
  const removeDenied = allowed.data?.remove?.allowed === false ? allowed.data.remove.reason ?? 'You may not remove this record.' : null
  const readOnly = !canWrite || !!writeDenied
  // Field access (P1.4): the record's own answer, else the list's (the levels are the person's, per type)
  const levels = allowed.data?.fields ?? meta?.field_access
  const fields = withFieldLevels(ownFields, levels, !readOnly)
  const withheldSince = useWithheldSince(props.client, row, levels, meta)
  const details: RecordTab = {
    id: 'details', label: 'Details', render: () => (
      <>
        {(writeDenied || !canWrite) && (
          <Callout tone="info" title="Read only">{writeDenied ?? `Your role lets you view ${props.title.toLowerCase()}, not change them.`}</Callout>
        )}
        <SavingForm key={row.id} save={save} onCancel={inTab ? undefined : close}
          form={{ version: row.version ?? undefined, withheldSince, schema: props.updateSchema, fields, defaultValues: props.toFormValues(row),
            readOnly, errorMessages: props.errorMessages, fieldLabels: props.fieldLabels }} />
      </>
    ),
  }
  // The server says whether the list keeps one (/meta capabilities).
  const history: RecordTab = { id: 'history', label: 'History',
    render: () => <RecordHistory resource={props.client} id={row.id} version={row.version ?? undefined}
      values={historyValues({ meta: meta?.fields, fields: ownFields })} /> }
  // A person's files on the record, where the list takes them and shows them to this person (/meta)
  const attachments = meta?.capabilities?.attachments
  const filesClient = props.client.files
  const files: RecordTab[] = attachments && filesClient ? [{ id: 'files', label: 'Files',
    render: () => <RecordFilesTab client={filesClient} id={row.id} capability={attachments}
      change={canWrite ? allowed.data?.files : { allowed: false, reason: `Your role lets you view ${props.title.toLowerCase()}, not change them.` }} /> }] : []
  // "Print / PDF" (record-pdf.md §6): the record as this person may see it, made by a POST (audited, a History line)
  // and shown from a blob in the viewer (Print, Download); never opened by the browser from the server's URL
  const printCap = meta?.capabilities?.print
  const printClient = props.client.print
  const title = props.recordTitle?.(row) ?? `${singular[0].toUpperCase()}${singular.slice(1)} #${row.id}`
  const print: RecordMenuItem[] = printCap && printClient ? [{ label: 'Print / PDF…', opensDialog: true,
    disabled: !printCap.allowed, disabledReason: printCap.allowed ? undefined : 'Your role does not let you print these.',
    onSelect: () => setPrinting({ key: `print-${row.id}-${Date.now()}`, title: `${title} (PDF)`, kind: 'pdf',
      load: async () => {
        const f = await printClient(row.id)
        void qc.invalidateQueries({ queryKey: ['platform-audit'] })  // its History now says who printed it
        return f
      } }) }] : []
  return (
    <>
      <RecordSheet
        title={title}
        subtitle={props.recordSubtitle?.(row)}
        badges={<>
          {row.active === false && <Mark of="column">{props.inactiveLabel ?? 'Inactive'}</Mark>}
          {readOnly && <Mark of={null} title="Your role or the record's rules">Read only</Mark>}
        </>}
        facts={props.recordFacts?.(row)}
        record={props.recordKey?.(row)}
        actions={props.recordActions?.(row)}
        // Only a record that has `active` can be deactivated: one without it (a buyer part number) offers no Deactivate.
        more={[...(canWrite && row.active === true
          ? [{ label: `${deactivateLabel}…`, onSelect: () => setConfirm(true), opensDialog: true, tone: 'destructive' as const, changes: true,
            disabled: !!removeDenied, disabledReason: removeDenied ?? undefined }] : []), ...print, ...(props.recordMore?.(row) ?? [])]}
        tabs={[...(props.detailTabs ? props.detailTabs(row, details) : [details]), ...files, ...(kept ? [history] : [])]}
      />
      <FileViewer source={printing} onClose={() => setPrinting(null)} />
      <ConfirmAction
        open={confirm}
        onOpenChange={setConfirm}
        title={`${deactivateLabel} this record?`}
        description="It stays on existing records but can no longer be chosen. It is never deleted."
        confirmLabel={deactivateLabel}
        destructive
        errorMessages={props.errorMessages}
        onConfirm={async () => {
          await deactivate()
          close()
        }}
      />
    </>
  )
}

function ImportSummary({ report }: { report: ImportReport }) {
  if (!report.ok) {
    return (
      <div className="flex flex-col gap-2">
        <p className="text-sm text-danger-600">Nothing will be written. Fix these {report.errors.length} problem(s) and import again:</p>
        <ul className="max-h-72 overflow-y-auto text-sm">
          {report.errors.map((e, i) => (
            <li key={i} className="border-t border-neutral-100 py-1">
              {/* a field's error names it by its label already: "Row 2: Name is missing" (UX round 4 H2) */}
              Row {e.row}{e.column && e.code !== 'csv.invalid' ? ` · ${e.column}` : ''}: {e.message}
            </li>
          ))}
        </ul>
      </div>
    )
  }
  const changed = report.rows.filter((r) => r.action !== 'unchanged')
  return (
    <div className="flex flex-col gap-2 text-sm">
      <p>{report.counts.create} new · {report.counts.update} changed · {report.counts.unchanged} unchanged</p>
      <ul className="max-h-72 overflow-y-auto">
        {changed.map((r) => (
          <li key={r.row} className="border-t border-neutral-100 py-1">
            <span className="font-medium">{r.key}</span> — {r.action}
            {r.action === 'update' && r.after && (
              <span className="text-neutral-500">
                {' '}({Object.keys(r.after).map((k) => `${k}: ${String(r.before?.[k] ?? '—')} → ${String(r.after?.[k] ?? '—')}`).join(', ')})
              </span>
            )}
          </li>
        ))}
      </ul>
    </div>
  )
}

import { useState, type ReactNode } from 'react'
import { z } from 'zod'
import {
  AllTasksPage, AutomaticRunsSwitch, ConnectionRunsTable, ConnectionsPage, ConnectionTestPanel, FileLinks, FilesPage, RunLogPage, RunLogTable, RunsPage, AuditLogPage, AuditLogSheet, Badge, MyTasksPage, TaskRecord, HealthPage, Button, CrudEditForm, CrudPage, CrudRecord, ListPage, NotificationsPage, PermissionProvider, QueryState, RecordActionBar,
  RecordActionDialog, RecordContainerContext, RecordFilesTab, RecordHistory, RecordSheet, Stack, Text, ViewsProvider,
  columnsOf, defineActions, formatDateTime, formatMoney, useRecord, useRecordActionItems,
  type ActionHost, type BarItem, type ColumnDef, type CrudPageProps, type FieldSpec, type RecordFact,
} from '@uniops/base-ui'
import type { GallerySection } from '../types'
import { Sample } from '../Sample'
import { galleryNotifications } from '../notificationsMemory'
import { galleryTasks, galleryTasksSample } from '../tasksMemory'
import { galleryConnection, galleryConnections } from '../connectionsMemory'
import { galleryFile, galleryFiles } from '../filesMemory'
import { galleryRecordFiles, galleryRecordFilesCapability } from '../recordFilesMemory'
import { CITIES, COMPANY_STATUSES, companiesClient, galleryAuditLog, galleryHealth, loadAuditLog, memoryViews, someCompanies, type Company, type CompanyInput } from '../memoryClient'

// Everything here runs on companiesClient (memoryClient.ts): search, filters, views, edits, actions and history all
// change the same 60 companies in memory, so a change made in one sample shows in the others.

const MANAGE = 'companies.manage'
const HOLD = 'companies.hold'
const GRANTED = new Set([MANAGE, HOLD, 'notifications.rules.manage', 'tasks.read', 'tasks.manage', 'connections.read', 'connections.run', 'connections.manage',
  'files.read', 'files.content.read', 'files.retry', 'runs.read'])

const statusTone = (v: string) => (v === 'Active' ? 'success' : v === 'On hold' ? 'warning' : 'info')
const col = columnsOf<Company>()
const columns: ColumnDef<Company, unknown>[] = [
  col.text('code', 'Code'),
  col.text('name', 'Name'),
  col.text('city', 'City'),
  col.status('status', 'Status', { tone: statusTone }),
  col.money('credit_limit', 'Credit limit', { currency: 'currency' }),
  col.bool('active', 'Active'),
  col.datetime('created_at', 'Created'),
]

// ── the record's form (CrudPage, CrudRecord, CrudEditForm) ──────────────────

const schema = z.object({
  code: z.string().trim().min(1, 'Required').max(20),
  name: z.string().trim().min(1, 'Required').max(255),
  city: z.string().min(1, 'Required'),
  status: z.string().min(1, 'Required'),
  credit_limit: z.string().trim().regex(/^\d+(\.\d{1,2})?$/, 'An amount, e.g. 12500.00'),
  currency: z.string().min(1, 'Required'),
  active: z.boolean(),
})
const options = (vs: readonly string[]) => vs.map((v) => ({ value: v, label: v }))
const fields: FieldSpec[] = [
  { name: 'code', label: 'Code', required: true, hint: 'Never changes after the company is made' },
  { name: 'name', label: 'Name', required: true },
  { name: 'city', label: 'City', type: 'select', options: options(CITIES), required: true },
  { name: 'status', label: 'Status', type: 'segmented', options: options(COMPANY_STATUSES), required: true },
  { name: 'credit_limit', label: 'Credit limit', required: true, section: 'Credit' },
  { name: 'currency', label: 'Currency', type: 'select', options: options(['CAD', 'USD']), required: true, section: 'Credit' },
  { name: 'active', label: 'Active', type: 'checkbox' },
]
const empty: CompanyInput = { code: '', name: '', city: 'Toronto', status: 'Prospect', credit_limit: '0.00', currency: 'CAD', active: true }
const facts = (r: Company): RecordFact[] => [
  { label: 'Credit limit', value: formatMoney(r.credit_limit), hint: r.currency },
  { label: 'Status', value: r.status, tone: r.status === 'On hold' ? 'warning' : 'neutral' },
  { label: 'City', value: r.city },
]

const crud: CrudPageProps<Company, CompanyInput, CompanyInput> = {
  title: 'Companies', singular: 'company', client: companiesClient, columns, writePermission: MANAGE,
  createSchema: schema, updateSchema: schema, fields, immutableOnEdit: ['code'],
  emptyValues: empty, toFormValues: (r) => ({ ...r }),
  errorMessages: { 'company.code_taken': 'Another company already has this code.' },
  recordTitle: (r) => r.name, recordSubtitle: (r) => r.code, recordFacts: facts,
}

// ── record actions (ListPage, RecordActionBar, RecordActionDialog) ──────────

const actions = defineActions<Company>([
  { id: 'hold', label: 'Put on hold', permission: HOLD, scope: 'group', placement: ['row', 'bulk', 'header'], primary: 1,
    eligible: (r) => (r.status === 'On hold' ? 'Already on hold' : true), whenNotFit: 'hidden',
    input: { reason: { label: 'Why it goes on hold' } },
    done: (n) => `${n} put on hold`, will: (n) => `${n} will be put on hold` },
  { id: 'release', label: 'Release hold', permission: HOLD, scope: 'group', placement: ['row', 'bulk', 'header'], primary: 1,
    eligible: (r) => (r.status === 'On hold' ? true : 'Not on hold'), whenNotFit: 'hidden',
    done: (n) => `${n} released`, will: (n) => `${n} will be released` },
])
const host: ActionHost<Company> = { run: companiesClient.action, name: (r) => r.name }

/** ListPage's record: its sheet, with the declared actions in its bar (the list is their host) and its history. */
function CompanySheet({ row }: { row: Company }) {
  const { items, dialog } = useRecordActionItems(row, actions)
  return (
    <>
      <RecordSheet title={row.name} subtitle={row.code} facts={facts(row)} bar={items}
        badges={!row.active && <Badge variant="neutral">Inactive</Badge>}
        tabs={[
          { id: 'overview', label: 'Overview', render: () => <Overview row={row} /> },
          { id: 'history', label: 'History', render: () => <RecordHistory resource={companiesClient} id={row.id} version={row.version} /> },
        ]} />
      {dialog}
    </>
  )
}

function Overview({ row }: { row: Company }) {
  return (
    <Stack gap={1}>
      <Text>{row.name} buys from us in {row.city}, in {row.currency}.</Text>
      <Text size="sm" tone="muted">Created {formatDateTime(row.created_at)} by {row.created_by_name}
        {row.updated_at ? ` · changed ${formatDateTime(row.updated_at)} by ${row.updated_by_name}` : ''}</Text>
    </Stack>
  )
}

// ── the samples that need state ─────────────────────────────────────────────

/** One company read by id, for the samples that show a record outside its list. */
function WithCompany({ id, children }: { id: number; children: (row: Company) => ReactNode }) {
  const q = useRecord(companiesClient, id)
  return <QueryState q={q}>{children}</QueryState>
}

function OneRecordTab() {
  const [closed, setClosed] = useState(false)
  if (closed) return <Button type="button" variant="secondary" onClick={() => setClosed(false)}>Open the record again</Button>
  return (
    <div className="rounded-md border border-neutral-200">
      <RecordContainerContext.Provider value={{ kind: 'tab', close: () => setClosed(true),
        back: <button type="button" className="text-primary-700 hover:underline" onClick={() => setClosed(true)}>← Back to Companies</button> }}>
        <WithCompany id={2}>{(row) => <CrudRecord row={row} close={() => setClosed(true)} props={crud} />}</WithCompany>
      </RecordContainerContext.Provider>
    </div>
  )
}

function EditBehindButton() {
  const [editing, setEditing] = useState(false)
  return (
    <WithCompany id={4}>{(row) => (editing
      ? <CrudEditForm row={row} props={crud} done={() => setEditing(false)} />
      : (
        <Stack gap={2}>
          <Text>{row.name} · {row.city} · {formatMoney(row.credit_limit, row.currency)} · version {row.version}</Text>
          <div><Button type="button" variant="secondary" onClick={() => setEditing(true)}>Edit</Button></div>
        </Stack>
      ))}
    </WithCompany>
  )
}

function SheetOnItsOwn() {
  const [open, setOpen] = useState(false)
  const row = someCompanies(6)[5]
  return (
    <>
      <Button type="button" variant="secondary" onClick={() => setOpen(true)}>Open {row.name}</Button>
      <RecordSheet open={open} onOpenChange={setOpen} title={row.name} subtitle={row.code} facts={facts(row)} size="md"
        more={[{ label: 'Print summary', onSelect: () => window.print() }]}
        tabs={[
          { id: 'overview', label: 'Overview', render: () => <Overview row={row} /> },
          { id: 'contacts', label: 'Contacts', count: 0, empty: 'No contacts yet', render: () => null },
        ]} />
    </>
  )
}

function Bar() {
  const [said, setSaid] = useState('Nothing chosen yet')
  const items: BarItem[] = [
    { id: 'approve', label: 'Approve', primary: 1, onSelect: () => setSaid('Approve chosen') },
    { id: 'email', label: 'Email statement', primary: 2, sends: 'an email to the customer', onSelect: () => setSaid('Email statement chosen') },
    { id: 'duplicate', label: 'Duplicate', onSelect: () => setSaid('Duplicate chosen') },
    { id: 'close', label: 'Close account', tone: 'destructive', fit: 'It has open orders', onSelect: () => setSaid('Close account chosen') },
    { id: 'print', label: 'Print', group: 'builtin', onSelect: () => setSaid('Print chosen') },
  ]
  return (
    <Stack gap={2}>
      <RecordActionBar items={items} />
      <Text size="sm" tone="muted">{said}</Text>
    </Stack>
  )
}

function ActionDialogSample() {
  const [open, setOpen] = useState(false)
  return (
    <WithCompany id={1}>{(row) => (
      <Stack gap={2}>
        <Text>{row.name}: {row.status} (version {row.version})</Text>
        <div><Button type="button" variant="secondary" onClick={() => setOpen(true)}>{row.status === 'On hold' ? 'Release hold…' : 'Put on hold…'}</Button></div>
        {open && <RecordActionDialog<Company> action={row.status === 'On hold' ? actions[1] : actions[0]} target={{ rows: [row] }} host={host}
          open onOpenChange={setOpen} />}
      </Stack>
    )}</WithCompany>
  )
}

function AuditLogSample() {
  const [open, setOpen] = useState(false)
  return (
    <>
      <Button type="button" variant="secondary" onClick={() => setOpen(true)}>Open audit log: PUT /companies/3</Button>
      <AuditLogSheet id="gallery-1" load={loadAuditLog} open={open} onOpenChange={setOpen} />
    </>
  )
}

function TaskRecordSamples() {
  const [open, closed] = [1, 2].map((id) => galleryTasksSample(id))
  return <Stack gap={2}>{open && <TaskRecord task={open} />}{closed && <TaskRecord task={closed} />}</Stack>
}

export const records: GallerySection = {
  id: 'records',
  title: 'Lists and records',
  intro: 'A server list with its search, filters, views and record sheet, and the record around it: its form, its actions, '
    + 'its history. Here they run on 60 companies in memory; search, filter, open a row, edit and save.',
  // RowActionMenu: the ⋯ menu in the ListPage sample's last column (it only draws inside a list, which hosts its actions).
  shows: ['ListPage', 'RowActionMenu', 'CrudPage', 'CrudRecord', 'CrudEditForm', 'RecordSheet', 'RecordActionBar', 'RecordActionDialog', 'RecordHistory',
    'AuditLogSheet', 'AuditLogPage', 'HealthPage', 'NotificationsPage', 'MyTasksPage', 'TaskRecord', 'AllTasksPage',
    'ConnectionsPage', 'AutomaticRunsSwitch', 'ConnectionTestPanel', 'ConnectionRunsTable', 'FilesPage', 'FileLinks', 'RunsPage',
    'RunLogPage', 'RunLogTable', 'RecordFilesTab'],
  Demo: () => (
    <PermissionProvider can={(k) => GRANTED.has(k)}>
      <ViewsProvider client={memoryViews}>
        <Stack gap={4}>
          <Sample name="ListPage" use="A read-only server list: search, column menus, filters, views, groups, totals, record actions, the row's sheet">
            <ListPage<Company> resource={companiesClient} title="Companies (read only)" columns={columns} fit={480}
              actions={actions} recordName={(r) => r.name} renderDetail={(row) => <CompanySheet row={row} />} />
          </Sample>
          <Sample name="CrudPage" use="A config table: the list, New, the record's form in its sheet, Deactivate, History">
            <CrudPage<Company, CompanyInput, CompanyInput> {...crud} />
          </Sample>
          <Sample name="CrudRecord" use="A CrudPage record outside its list, in a tab of its own: the same form, tabs and History">
            <OneRecordTab />
          </Sample>
          <Sample name="CrudEditForm" use="A record view that shows its facts first and its form behind Edit">
            <EditBehindButton />
          </Sample>
          <Sample name="RecordSheet" use="One record in a side sheet: title, facts, action bar, tabs (a list opens it, or a page on its own)">
            <SheetOnItsOwn />
          </Sample>
          <Sample name="RecordActionBar" use="A record's actions: at most two buttons that fit now, the rest in the more menu">
            <Bar />
          </Sample>
          <Sample name="RecordActionDialog" use="The confirm step of a record action: the dry run, its reason or form, then the run">
            <ActionDialogSample />
          </Sample>
          <Sample name="RecordHistory" use="Who changed what and when on one record, newest first (a record's History tab)">
            <RecordHistory resource={companiesClient} id={3} />
          </Sample>
          <Sample name="AuditLogSheet" use="One audit log in a sheet: the request, the service actions, the entity changes">
            <AuditLogSample />
          </Sample>
          <Sample name="AuditLogPage" use="Changes (each record linked while the reader may open it, a deleted one said so), Requests (who called what, the outcome) and Security (refusals, sign-ins, accounts linked, sessions ended, start-ups; filter by level, what, person, time); Login-as marked; a row opens its entry, a security event its sheet with every detail">
            <AuditLogPage client={galleryAuditLog} security />
          </Sample>
          <Sample name="HealthPage" use="Health: each check with its result in words (an outbox or scheduled jobs this app does not have are said and never counted), the background tasks with the error's type only, what the server runs with as on/off and the names of the secrets set (never a value), each logger's level. Made-up here; the real one is Administration → Health">
            <HealthPage client={galleryHealth} />
          </Sample>
          <Sample name="NotificationsPage" use="Notification rules: when this happens, do these steps, each rule in one sentence. New makes a rule with one e-mail; its Steps tab is the step builder, Try says which way a real record would go and who would be told; a test goes only to oneself. History: every message, and why one was not sent">
            <NotificationsPage client={galleryNotifications} />
          </Sample>
          <Sample name="MyTasksPage" use="My tasks, for every user: what they are asked to do, theirs or their role's, grouped Overdue / Today / This week / Later / No date; Done where a person closes it, how it ends where the system does; Recently closed (30 days). The record is a link only for who may open it (TaskRecord)">
            <MyTasksPage client={galleryTasks} />
          </Sample>
          <Sample name="TaskRecord" use="The record a task is about: its name as a link for who may open it, else its number with why there is no link">
            <TaskRecordSamples />
          </Sample>
          <Sample name="AllTasksPage" use="All tasks (tasks.read): everyone's, as data access allows; Reassign, Change due date and Dismiss with a reason for who manages tasks; an inactive assignee marked">
            <AllTasksPage client={galleryTasks} />
          </Sample>
          <Sample name="ConnectionsPage" use="Connections (SFTP): each with its schedule, last and next run, Login refused and Overdue marked; the record has Test, Run now and Runs, Clear login latch in its ⋯. The secret is only a name: its value is set on the server, never here. Made-up here; the real one is Administration → Connections">
            <ConnectionsPage client={galleryConnections} prefix="GALLERY" />
          </Sample>
          <Sample name="AutomaticRunsSwitch" use="Every connection's automatic runs at once: Pause all, or Turn on… with a reason (kept in the audit log)">
            <AutomaticRunsSwitch client={galleryConnections} />
          </Sample>
          <Sample name="ConnectionTestPanel" use="A connection's Test: reads only, each step in words, stops at the first that fails; an unpinned host key shows its fingerprint and Pin this key">
            <ConnectionTestPanel client={galleryConnections} row={galleryConnection(1)} />
          </Sample>
          <Sample name="ConnectionRunsTable" use="A connection's runs, newest first: how it started, its result, what happened in words">
            <ConnectionRunsTable client={galleryConnections} id={1} />
          </Sample>
          <Sample name="FilesPage" use="Files: each file received or sent, its status, the records it belongs to (a link only where you may open it) or why none; the record has its log, history and Download the original (files.content.read, recorded each time, always a download); Read again and Ignore on a received file nobody could read. Made-up here; the real one is Administration → Files">
            <FilesPage client={galleryFiles} runsReadable />
          </Sample>
          <Sample name="FileLinks" use="The records a file belongs to: a link where you may open the record, its name only where not, or why it belongs to none">
            <Stack gap={2}><FileLinks file={galleryFile(1)} /><FileLinks file={galleryFile(4)} /></Stack>
          </Sample>
          <Sample name="RunsPage" use="Runs: every scheduled job's runs, newest first, what happened in words; a run's record shows its log. Followed live while one runs">
            <RunsPage client={galleryFiles} />
          </Sample>
          <Sample name="RunLogPage" use="The run log: what each run did, in words only (never a server's reply or a secret); append-only">
            <RunLogPage client={galleryFiles} />
          </Sample>
          <Sample name="RunLogTable" use="Only one run's or one file's lines (a fixed filter), inside its record">
            <RunLogTable client={galleryFiles} fixed={[{ field: 'file_id', op: 'eq', value: '1', label: 'File #1' }]} />
          </Sample>
          <Sample name="RecordFilesTab" use="A record's Files tab (CrudPage adds it where the list takes files): attach one at a time with a note, view a PDF, a picture or text, download, replace or remove with a reason">
            <RecordFilesTab client={galleryRecordFiles} id={1} capability={galleryRecordFilesCapability} />
          </Sample>
        </Stack>
      </ViewsProvider>
    </PermissionProvider>
  ),
}

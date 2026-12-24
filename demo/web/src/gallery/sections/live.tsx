import { useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import {
  Button, Cluster, ListPage, Mark, PermissionProvider, Stack, TableSettingsDialog, Text, ViewsProvider,
  columnsOf, type ColumnDef, type TableSettingsTarget,
} from '@uniops/base-ui'
import type { GallerySection } from '../types'
import { Sample } from '../Sample'
import { memoryViews } from '../memoryClient'
import { JOBS_RESOURCE, jobsClient, jobsTableSettings, startJobs, type Job } from '../jobsMemory'

// Everything here runs on jobsMemory.ts: six import jobs that move Queued → Running → Done a step each time the list
// is read, and the list's table settings, kept in memory.

const views = { ...memoryViews, tableSettings: jobsTableSettings }
const target: TableSettingsTarget = { resource: JOBS_RESOURCE, basePath: jobsClient.basePath, client: jobsTableSettings }

const tone = (s: string) => (s === 'Done' ? 'success' : s === 'Failed' ? 'danger' : s === 'Running' ? 'info' : 'neutral')
const col = columnsOf<Job>()
const columns: ColumnDef<Job, unknown>[] = [
  col.text('name', 'Name'),
  { accessorKey: 'status', header: 'Status', cell: ({ row: { original: j } }) => <Mark of="column" tone={tone(j.status)}>{j.status}</Mark> },
  col.bool('urgent', 'Urgent'),
  col.datetime('started_at', 'Started'),
]

function JobsList() {
  const qc = useQueryClient()
  return (
    <Stack gap={3}>
      <ListPage<Job> resource={jobsClient} title="Import jobs" columns={columns} fit={320} />
      <Cluster gap={2}>
        <Button size="sm" variant="secondary" onClick={() => { startJobs(); void qc.invalidateQueries({ queryKey: ['platform-list', jobsClient.basePath] }) }}>Start three jobs again</Button>
        <Text size="sm" tone="muted">Then watch the status line above the table: it counts the jobs in progress until they finish.</Text>
      </Cluster>
    </Stack>
  )
}

function SettingsSample() {
  const [open, setOpen] = useState(false)
  return <>
    <Button variant="secondary" onClick={() => setOpen(true)}>Table settings of Import jobs…</Button>
    <TableSettingsDialog target={target} open={open} onOpenChange={setOpen} />
  </>
}

export const live: GallerySection = {
  id: 'live',
  title: 'Lists that refresh themselves',
  intro: 'A list of work that changes on its own (imports, exports, sync jobs) reads itself again while some of its rows are '
    + 'still in progress, and stops when they finish. Which rows count as in progress, how often to read and when to give up '
    + 'are the table settings: a code default, changed for everyone by whoever manages the configuration.',
  shows: ['ViewPicker', 'TableSettingsDialog'],
  Demo: () => (
    <PermissionProvider can={() => true}>
      <ViewsProvider client={views}>
        <Stack gap={4}>
          <Sample name="ViewPicker" use={'The View list after the search: system views, your own views, and at its foot "This table → Table settings…" '
            + 'for whoever may change them. Here the list also shows the live status line: "N in progress · refreshing" while jobs run, '
            + '"Still in progress" when nothing has changed for a while'}>
            <JobsList />
          </Sample>
          <Sample name="TableSettingsDialog" use={'The list\'s table settings, for everyone who opens it: up to four rules for "in progress" '
            + '(Status is any of Queued, Running; a yes/no field such as Urgent is a Yes/No choice), how often to refresh, and when to stop. '
            + 'Saved with who and when; Reset to default goes back to the code\'s own settings'}>
            <SettingsSample />
          </Sample>
        </Stack>
      </ViewsProvider>
    </PermissionProvider>
  ),
}

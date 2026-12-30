import { useState } from 'react'
import { Link } from 'react-router-dom'
import { AlertCircle, Send } from 'lucide-react'
import {
  PageTitle, PageDescription, Pagination, SortTh, useSort, sortParams, TBody, THead, Table, Td, Th, Tr, Card,
  buttonVariants, ClampText, TableScroll,
} from '@uniops/shell'
import { AccessAreaBadge } from '@/components/StatusBadge'
import { InvitationStatusBadge } from '@/components/InvitationStatusBadge'
import { dateRange, useInvitations } from '@/services/invitations'

/** vms-api /invitations ?sort= keys (app/api/v1/invitations.py INVITATION_SORTABLE). */
type InvitationSortKey = 'start_date' | 'company_or_event' | 'status' | 'created_at'

export default function InvitationListPage() {
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(50)
  const [sort, onSort] = useSort<InvitationSortKey>(null, () => setPage(1))
  const { data, isLoading, error } = useInvitations({ page, page_size: pageSize, ...sortParams(sort) })
  const items = data?.items ?? []
  const total = data?.total ?? 0

  return (
    <div>
      <div className="flex items-start justify-between">
        <div>
          <PageTitle>Invitations</PageTitle>
          <PageDescription>{total} total · the contact enters the visitors on a public form</PageDescription>
        </div>
        <Link to="/invitations/new" className={buttonVariants()}>
          <Send aria-hidden className="h-4 w-4" />
          Invite Visitors
        </Link>
      </div>

      {error && (
        <div className="mt-4 flex items-center gap-2 rounded-md border border-danger-line bg-danger-soft px-3 py-2 text-sm text-danger-fg">
          <AlertCircle className="h-4 w-4" />
          {error.message}
        </div>
      )}

      <Card inset className="mt-6 overflow-hidden">
        <TableScroll scroll="x" bare>
          <Table density="compact" fit className="min-w-full divide-y divide-line">
            <THead>
              <Tr>
                <SortTh label="Company / Event" sortKey="company_or_event" sort={sort} onSort={onSort} className="py-2.5" />
                <SortTh label="Dates" sortKey="start_date" sort={sort} onSort={onSort} className="py-2.5" />
                <Th className="py-2.5 hidden md:table-cell">Host</Th>
                <Th className="py-2.5 hidden md:table-cell">Area</Th>
                <Th className="py-2.5">Visitors</Th>
                <SortTh label="Status" sortKey="status" sort={sort} onSort={onSort} className="py-2.5" />
              </Tr>
            </THead>
            <TBody className="text-sm">
              {isLoading && (
                <Tr><Td align="center" colSpan={6} className="text-fg-muted">Loading…</Td></Tr>
              )}
              {!isLoading && items.length === 0 && (
                <Tr><Td align="center" colSpan={6} className="text-fg-muted">No invitations yet.</Td></Tr>
              )}
              {items.map((inv) => (
                <Tr key={inv.id} className="hover:bg-primary-50/30">
                  <Td>
                    <Link to={`/invitations/${inv.id}`} className="text-primary-700 hover:underline">
                      <ClampText>{inv.company_or_event}</ClampText>
                    </Link>
                  </Td>
                  <Td className="whitespace-nowrap text-fg-secondary">{dateRange(inv)}</Td>
                  <Td className="hidden md:table-cell text-fg-secondary"><ClampText>{inv.host_name ?? '—'}</ClampText></Td>
                  <Td className="hidden md:table-cell"><AccessAreaBadge area={inv.access_area} /></Td>
                  <Td className="text-fg-secondary">{inv.entry_count} / {inv.expected_visitors}</Td>
                  <Td><InvitationStatusBadge status={inv.status} /></Td>
                </Tr>
              ))}
            </TBody>
          </Table>
        </TableScroll>
        {total > 0 && (
          <Pagination
            page={page} pageSize={pageSize} total={total}
            onPageChange={setPage}
            onPageSizeChange={(s) => { setPageSize(s); setPage(1) }}
          />
        )}
      </Card>
    </div>
  )
}

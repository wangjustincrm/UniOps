/** The visitor's own page — opened from the link in their confirmation
 *  email, with NO login. Shows their first name, the day, the planned times,
 *  the Host and the area, and their personal QR code. The QR code is the
 *  check-in link: the Host's phone camera opens it in VMS (behind the login).
 *  Rendered outside the VMS layout (App.tsx), like the registration form. */
import { useEffect, useState } from 'react'
import { useParams } from 'react-router-dom'
import { QRCodeSVG } from 'qrcode.react'
import { AlertCircle } from 'lucide-react'
import { Card, Spinner } from '@uniops/shell'
import { formatDate } from '@/lib/utils'
import { fetchMyVisit, type MyVisit } from '@/lib/publicApi'

export default function MyVisitPage() {
  const { token = '' } = useParams<{ token: string }>()
  const [visit, setVisit] = useState<MyVisit | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let live = true
    fetchMyVisit(token)
      .then((v) => { if (live) setVisit(v) })
      .catch((e: unknown) => { if (live) setError(e instanceof Error ? e.message : 'Could not load your visit.') })
    return () => { live = false }
  }, [token])

  return (
    <div className="min-h-screen bg-canvas">
      <div className="mx-auto max-w-md px-4 py-6 sm:py-10">
        {error ? (
          <Card inset className="p-5">
            <p className="flex items-start gap-2 text-sm text-danger-fg">
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />{error}
            </p>
          </Card>
        ) : !visit ? (
          <div className="flex justify-center py-20"><Spinner /></div>
        ) : (
          <Card inset className="p-5 text-center">
            <h1 className="text-lg font-semibold text-fg">Hello {visit.first_name}</h1>
            <p className="mt-1 text-sm text-fg-secondary">Show this QR code to your host when you arrive.</p>
            <div className="mt-4 inline-block rounded-md bg-white p-3">
              <QRCodeSVG value={visit.check_in_url} size={240} />
            </div>
            <dl className="mt-4 space-y-1.5 text-left text-sm">
              <Line label="Date" value={formatDate(visit.visit_date)} />
              <Line label="Planned times" value={`${visit.planned_arrival ?? '—'} – ${visit.planned_departure ?? '—'}`} />
              <Line label="Host" value={visit.host_name || '—'} />
              <Line label="Area" value={visit.site} />
            </dl>
            <p className="mt-4 text-xs text-fg-muted">This code is yours only. Please do not share this page.</p>
            {/* Plain text from VMS Admin → Privacy Notice; React escapes it. */}
            {visit.privacy_notice && (
              <p className="mt-3 whitespace-pre-line text-2xs text-fg-muted">{visit.privacy_notice}</p>
            )}
          </Card>
        )}
      </div>
    </div>
  )
}

function Line({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex justify-between gap-3">
      <dt className="text-fg-muted">{label}</dt>
      <dd className="text-right font-medium text-fg">{value}</dd>
    </div>
  )
}

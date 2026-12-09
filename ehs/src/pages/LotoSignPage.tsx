/**
 * ★ Round 22: logging on and off a group LOTO from a phone.
 *
 * HSE: "have the workers scan the loto permit QR code from their mobile device
 * and a log on or off form will be presented where they can easily sign onto
 * and off the permit without having to navigate to the entire form. this form
 * should view appropriately on a mobile device and should include fields like
 * the logged in workers name, a green coloured log on and a blue coloured log
 * off button, a signature field, and a save button. this information would be
 * visible on the main form."
 *
 * The permit's QR code lands here (the QR resolver sends a LOTO permit's code
 * to this page). It writes the same sign on/off sheet (ENG-F601.01) as the
 * permit's own screen, for the signed-in worker only. Logging on still asks
 * what the paper sheet asks: the lock number and the verification initials.
 */
import { useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { LogIn, LogOut, ShieldCheck } from 'lucide-react'
import { api } from '@/lib/api'
import { formatDateTime } from '@/lib/formatDate'
import { useMyProfile } from '@/hooks/useMyProfile'
import { SignaturePad } from '@/components/SignaturePad'
import { buttonClass, Card, ErrorNote, Field, inputClass, primaryButton } from '@/components/ui'
import type { LotoWorker } from '@/components/permits/paper'

interface LotoMe {
  permit_id: string; permit_no: string; status: string; live: boolean
  person_name: string | null; has_loto_cert: boolean
  cannot_log_on: string | null
  signed_on: LotoWorker | null
  workers_on: number
  /** ★ Round 23: what is locked out, so the worker knows it is the right LOTO. */
  work_description?: string | null
  equipment?: string[]
}

const GREEN = `${buttonClass} min-h-[52px] bg-success-700 text-white hover:bg-success-800`
const BLUE = `${buttonClass} min-h-[52px] bg-info-600 text-white hover:bg-info-700`

export default function LotoSignPage() {
  const { id = '' } = useParams()
  const qc = useQueryClient()
  const profile = useMyProfile()
  const [action, setAction] = useState<'on' | 'off' | null>(null)
  const [lock, setLock] = useState('')
  const [verified, setVerified] = useState('')
  const [signature, setSignature] = useState<string | null>(null)
  const [saved, setSaved] = useState<string | null>(null)

  const me = useQuery({
    queryKey: ['loto-me', id],
    queryFn: () => api.get<LotoMe>(`/api/v1/permits/${id}/loto-me`),
    enabled: Boolean(id),
    retry: false,
  })
  const save = useMutation({
    mutationFn: () => api.post<LotoMe>(`/api/v1/permits/${id}/loto-me`, {
      action, signature,
      ...(action === 'on' ? { lock_no: lock.trim(), verified_initials: verified.trim() } : {}),
    }),
    onSuccess: (next) => {
      qc.setQueryData(['loto-me', id], next)
      // The permit's own screen shows the same sheet.
      qc.invalidateQueries({ queryKey: ['permit-paper', id] })
      setSaved(action === 'on' ? 'You are signed on.' : 'You are signed off.')
      setAction(null); setLock(''); setVerified(''); setSignature(null)
    },
  })

  if (me.isLoading) {
    return <p className="p-6 text-center text-sm text-neutral-500">Opening the LOTO…</p>
  }
  if (me.error || !me.data) {
    return (
      <div className="mx-auto max-w-md p-4">
        <ErrorNote error={me.error} />
        <Link to={`/permits/${id}`} className="mt-3 inline-block text-sm text-primary-700 hover:underline">
          Open the permit
        </Link>
      </div>
    )
  }

  const m = me.data
  const on = m.signed_on
  const ready = action === 'on'
    ? Boolean(lock.trim() && verified.trim() && signature)
    : action === 'off' ? Boolean(signature) : false
  const pick = (a: 'on' | 'off') => {
    setAction(a); setSaved(null); save.reset()
  }

  return (
    <div className="mx-auto max-w-md p-4">
      <Card>
        <div className="flex items-start gap-3">
          <ShieldCheck className="mt-0.5 h-6 w-6 shrink-0 text-primary-600" aria-hidden />
          <div className="min-w-0">
            <p className="text-xs uppercase tracking-wider text-neutral-400">
              Group LOTO · sign on/off
            </p>
            <h1 className="break-words text-base font-bold text-neutral-900">{m.permit_no}</h1>
            <p className="text-xs text-neutral-500">
              {m.live ? 'Live' : `Not live (${m.status})`} · {m.workers_on} signed on
            </p>
            {m.work_description && (
              <p className="mt-1 break-words text-sm text-neutral-700">{m.work_description}</p>
            )}
            {(m.equipment ?? []).length > 0 && (
              <div className="mt-1.5">
                <p className="text-xs font-medium text-neutral-500">Equipment</p>
                <ul className="list-disc pl-5 text-sm text-neutral-900">
                  {m.equipment!.map((e, i) => <li key={i} className="break-words">{e}</li>)}
                </ul>
              </div>
            )}
          </div>
        </div>
      </Card>

      <div className="mt-3 rounded-xl border border-neutral-200 bg-white p-3.5">
        <p className="text-xs font-medium text-neutral-500">Worker</p>
        <p className="text-base font-semibold text-neutral-900">{m.person_name ?? '—'}</p>
        {on ? (
          <p className="mt-1 text-sm text-success-700">
            Signed on {formatDateTime(on.signed_on_at)}{on.lock_no ? ` · lock ${on.lock_no}` : ''}
          </p>
        ) : (
          <p className="mt-1 text-sm text-neutral-600">Not signed on.</p>
        )}
        {saved && (
          <p role="status" className="mt-2 rounded-lg bg-success-50 px-3 py-2 text-sm font-semibold text-success-800">
            {saved} It shows on the permit.
          </p>
        )}

        <div className="mt-3 grid grid-cols-2 gap-2">
          <button type="button" aria-pressed={action === 'on'}
                  className={`${GREEN} ${action === 'on' ? 'ring-2 ring-success-800 ring-offset-2' : ''}`}
                  disabled={Boolean(m.cannot_log_on) || save.isPending}
                  onClick={() => pick('on')}>
            <LogIn className="h-4 w-4" aria-hidden />
            Log on
          </button>
          <button type="button" aria-pressed={action === 'off'}
                  className={`${BLUE} ${action === 'off' ? 'ring-2 ring-info-800 ring-offset-2' : ''}`}
                  disabled={!on || save.isPending}
                  onClick={() => pick('off')}>
            <LogOut className="h-4 w-4" aria-hidden />
            Log off
          </button>
        </div>
        {m.cannot_log_on && !on && (
          <p className="mt-2 text-xs text-warning-700">{m.cannot_log_on}</p>
        )}

        {action === 'on' && (
          <div className="mt-3 flex flex-col gap-2">
            <p className="text-xs text-neutral-500">
              Put your lock on, walk the isolation and confirm that the LOTO provides full
              protection, then initial the verification.
            </p>
            <Field label="Lock #">
              <input className={inputClass} value={lock} maxLength={40}
                     onChange={(e) => setLock(e.target.value)} />
            </Field>
            <Field label="Verified (your initials)">
              <input className={inputClass} value={verified} maxLength={10}
                     onChange={(e) => setVerified(e.target.value)} />
            </Field>
          </div>
        )}
        {action && (
          <div className="mt-3">
            <SignaturePad value={signature} onChange={setSignature}
                          savedSignature={profile.data?.signature_image ?? null}
                          label={action === 'on' ? 'Sign on here' : 'Sign off here'} />
          </div>
        )}
        <ErrorNote error={save.error} />
        {action && (
          <button type="button" className={`${primaryButton} mt-3 w-full`}
                  disabled={!ready || save.isPending}
                  onClick={() => { if (!save.isPending) save.mutate() }}>
            {save.isPending ? 'Saving…' : 'Save'}
          </button>
        )}
      </div>

      <Link to={`/permits/${m.permit_id}`}
            className="mt-3 inline-block text-sm text-primary-700 hover:underline">
        Open the full permit
      </Link>
    </div>
  )
}

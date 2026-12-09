/**
 * The group LOTO permit (ENG-F600.01) and its authorized worker sign on/off
 * sheet (ENG-F601.01), as on paper.
 *
 * ★ "If no one is signed on, the LOTO is not valid." — said at the top, in
 * red, whenever it is so. ★ "Removal (Initial) (Reverse Order)" — only the
 * last point still isolated offers its removal, and the server refuses any
 * other. ★ A shift hand-over is a new person signing on and verifying.
 *
 * ★ Round 21, HSE: "we can eliminate the building number … remove the number
 * is the building number + year, month, day. as each permit has a unique
 * number … page numbers can be removed". The permit number is the LOTO's
 * number, on the permit, the sign on/off sheet and the continuation link.
 *
 * ★ Round 22, HSE: "a person who completes the isolation can not be the same
 * person that verifies it for safety purposes." Whoever completed a point is
 * not offered its verification; the server refuses it too.
 */
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation } from '@tanstack/react-query'
import { Trash2 } from 'lucide-react'
import { api } from '@/lib/api'
import { formatDateTime } from '@/lib/formatDate'
import { useEhsAuth } from '@/store/auth'
import { SignaturePad } from '@/components/SignaturePad'
import {
  ErrorNote, Field, inputClass, LinkButton, secondaryButton, SectionTitle,
} from '@/components/ui'
import { CertifiedPersonSelect, type StaffPick } from './CertifiedPersonSelect'
import { PaperRoster } from './PaperRoster'
import { type LotoPoint, type PaperLists, type PaperPermit, type PaperView } from './paper'

export function LotoSheet({ permit, paper, lists, editable, mayRecord, onSaved }: {
  permit: PaperPermit; paper: PaperView; lists: PaperLists['loto']
  editable: boolean; mayRecord: boolean; onSaved: () => void
}) {
  const live = permit.status === 'issued'
  return (
    <div className="mt-4">
      {live && permit.loto_valid === false && (
        <p className="mb-3 rounded-lg border-l-4 border-danger-600 bg-danger-50 px-3 py-2 text-sm font-semibold text-danger-700">
          Not valid: nobody is signed on. All authorized workers of LOTO for this job
          must be signed on to this form.
        </p>
      )}
      <LotoHeader permit={permit} paper={paper} />
      <PaperRoster permitId={permit.id} form="loto" roles={lists.roles} roster={paper.roster}
                   editable={editable} onSaved={onSaved} title="Approved, prepared, completed, verified" />
      <IsolationTable permitId={permit.id} points={paper.points} editable={editable}
                      mayRecord={mayRecord && !['closed', 'cancelled'].includes(permit.status)}
                      anyoneOn={paper.workers.some((w) => !w.signed_off_at)} onSaved={onSaved} />
      {/* An authorized worker signs themself on and off; the server decides
          who else may record it (whoever runs the permit). */}
      <SignOnSheet permitId={permit.id} permitNo={permit.permit_no} paper={paper} live={live}
                   onSaved={onSaved} />
      <p className="mt-3 text-xs text-neutral-500">
        All completed LOTO documents must be returned to the CRM Environmental Health &amp; Safety
        officer for retention. This document can be extended by using it as a continuation of the
        MASTER DOCUMENT.
      </p>
    </div>
  )
}

function LotoHeader({ permit, paper }: { permit: PaperPermit; paper: PaperView }) {
  return (
    <dl className="grid gap-2 text-sm sm:grid-cols-3">
      <div>
        <dt className="text-xs font-medium text-neutral-500">Permit number</dt>
        <dd className="font-mono text-neutral-900">{permit.permit_no}</dd>
      </div>
      <div>
        <dt className="text-xs font-medium text-neutral-500">Master or continuation</dt>
        <dd className="text-neutral-900">
          {paper.master ? (
            <>Continuation of <Link className="font-mono text-primary-700 hover:underline"
                                    to={`/permits/${paper.master.id}`}>{paper.master.permit_no}</Link></>
          ) : 'Master document'}
          {paper.continuations.length > 0 && (
            <span className="block text-xs text-neutral-500">
              Continued on {paper.continuations.map((c, i) => (
                <span key={c.id}>{i > 0 && ', '}
                  <Link className="font-mono text-primary-700 hover:underline"
                        to={`/permits/${c.id}`}>{c.permit_no}</Link>
                </span>
              ))}
            </span>
          )}
        </dd>
      </div>
      <div>
        <dt className="text-xs font-medium text-neutral-500">Date/time issued</dt>
        <dd className="text-neutral-900">
          {permit.issued_at ? formatDateTime(permit.issued_at) : 'Not issued'}
          {permit.issued_by_name && <span className="block text-xs text-neutral-500">{permit.issued_by_name}</span>}
        </dd>
      </div>
    </dl>
  )
}

function IsolationTable({ permitId, points, editable, mayRecord, anyoneOn, onSaved }: {
  permitId: string; points: LotoPoint[]; editable: boolean; mayRecord: boolean
  anyoneOn: boolean; onSaved: () => void
}) {
  const [device, setDevice] = useState('')
  const [position, setPosition] = useState('')
  const [lock, setLock] = useState('')
  const [initials, setInitials] = useState('')
  const me = useEhsAuth((st) => st.user?.id) ?? null
  const add = useMutation({
    mutationFn: () => api.post(`/api/v1/permits/${permitId}/loto-points`, {
      device, isolation_position: position || null, lock_no: lock || null,
    }),
    onSuccess: () => { setDevice(''); setPosition(''); setLock(''); onSaved() },
  })
  const mark = useMutation({
    mutationFn: ({ id, step }: { id: string; step: string }) =>
      api.post(`/api/v1/permits/${permitId}/loto-points/${id}/${step}`, { initials }),
    onSuccess: onSaved,
  })
  const remove = useMutation({
    mutationFn: (id: string) => api.del(`/api/v1/permits/${permitId}/loto-points/${id}`),
    onSuccess: onSaved,
  })
  // ★ Reverse order: the last point still isolated is the only one to remove.
  const nextOff = [...points].reverse().find((p) => p.completed_initials && !p.removed_initials)

  const cell = (p: LotoPoint, step: 'completed' | 'verified' | 'removed') => {
    const done = p[`${step}_initials` as const]
    if (done) {
      const by = p[`${step}_by_name` as const]
      const at = p[`${step}_at` as const]
      return <span title={`${by ?? ''} ${formatDateTime(at)}`}>{done}</span>
    }
    const ready = step === 'completed' ? !!p.lock_no
      : step === 'verified' ? !!p.completed_initials
        : nextOff?.id === p.id && !anyoneOn
    if (!mayRecord || !ready) return <span className="text-neutral-300">—</span>
    const sameInitials = !!initials.trim()
      && initials.trim().toLowerCase() === (p.completed_initials ?? '').trim().toLowerCase()
    if (step === 'verified' && ((me && p.completed_by_id === me) || sameInitials)) {
      return (
        <span className="text-xs text-warning-700">
          {me && p.completed_by_id === me
            ? 'You completed it: somebody else verifies'
            : 'Same initials as Completed: somebody else verifies'}
        </span>
      )
    }
    return (
      <LinkButton disabled={!initials.trim() || mark.isPending}
                  onClick={() => { if (!mark.isPending) mark.mutate({ id: p.id, step }) }}>
        Initial
      </LinkButton>
    )
  }

  return (
    <section className="mt-4">
      <SectionTitle className="mb-1.5">Energy isolation</SectionTitle>
      {mayRecord && points.length > 0 && (
        <div className="mb-2 flex items-end gap-2" data-print="hide">
          <Field label="Your initials" hint="Entered against each step you initial">
            <input className={`${inputClass} !w-24`} value={initials} maxLength={10}
                   onChange={(e) => setInitials(e.target.value)} />
          </Field>
          <p className="pb-2 text-xs text-neutral-500">
            The person who completes an isolation cannot verify it.
          </p>
          {anyoneOn && nextOff && (
            <p className="pb-2 text-xs text-neutral-500">
              Isolation is removed after every authorized worker has signed off.
            </p>
          )}
        </div>
      )}
      <div className="overflow-x-auto">
        <table className="w-full min-w-[640px] text-left text-sm">
          <thead className="text-xs text-neutral-500">
            <tr>
              <th className="py-1 pr-2 font-medium">#</th>
              <th className="py-1 pr-2 font-medium">Energy isolating device</th>
              <th className="py-1 pr-2 font-medium">Isolation position</th>
              <th className="py-1 pr-2 font-medium">Lock #</th>
              <th className="py-1 pr-2 font-medium">Completed (initial)</th>
              <th className="py-1 pr-2 font-medium">Verification (initial)</th>
              <th className="py-1 pr-2 font-medium">Removal (initial) (reverse order)</th>
              {editable && <th className="py-1" aria-label="Remove" />}
            </tr>
          </thead>
          <tbody>
            {points.length === 0 && (
              <tr><td colSpan={8} className="py-2 text-neutral-500">No isolation points listed.</td></tr>
            )}
            {points.map((p) => (
              <tr key={p.id} className="border-t border-neutral-100">
                <td className="py-1.5 pr-2 tabular-nums">{p.seq}</td>
                <td className="py-1.5 pr-2">{p.device}</td>
                <td className="py-1.5 pr-2">{p.isolation_position ?? '—'}</td>
                <td className="py-1.5 pr-2">{p.lock_no ?? '—'}</td>
                <td className="py-1.5 pr-2">{cell(p, 'completed')}</td>
                <td className="py-1.5 pr-2">{cell(p, 'verified')}</td>
                <td className="py-1.5 pr-2">{cell(p, 'removed')}</td>
                {editable && (
                  <td className="py-1.5">
                    {!p.completed_initials && (
                      <LinkButton tone="danger" aria-label={`Remove point ${p.seq}`}
                                  disabled={remove.isPending}
                                  onClick={() => { if (!remove.isPending) remove.mutate(p.id) }}>
                        <Trash2 className="h-3.5 w-3.5" aria-hidden />
                      </LinkButton>
                    )}
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <ErrorNote error={mark.error || remove.error} />
      {editable && (
        <div className="mt-2 grid gap-2 rounded-lg border border-neutral-200 p-2.5 sm:grid-cols-[2fr_1fr_1fr_auto] sm:items-end"
             data-print="hide">
          <Field label="Energy isolating device">
            <input className={inputClass} value={device} onChange={(e) => setDevice(e.target.value)}
                   placeholder="MCC-3 breaker 12" />
          </Field>
          <Field label="Isolation position">
            <input className={inputClass} value={position} onChange={(e) => setPosition(e.target.value)}
                   placeholder="Off" />
          </Field>
          <Field label="Lock #">
            <input className={inputClass} value={lock} onChange={(e) => setLock(e.target.value)} />
          </Field>
          <button type="button" className={secondaryButton} disabled={!device.trim() || add.isPending}
                  onClick={() => { if (!add.isPending) add.mutate() }}>
            Add the point
          </button>
          <div className="sm:col-span-4"><ErrorNote error={add.error} /></div>
        </div>
      )}
    </section>
  )
}

function SignOnSheet({ permitId, permitNo, paper, live, onSaved }: {
  permitId: string; permitNo: string; paper: PaperView; live: boolean; onSaved: () => void
}) {
  const [person, setPerson] = useState<StaffPick | null>(null)
  const [lock, setLock] = useState('')
  const [verified, setVerified] = useState('')
  const [signature, setSignature] = useState<string | null>(null)
  const [offId, setOffId] = useState<string | null>(null)
  const [offSig, setOffSig] = useState<string | null>(null)

  const on = useMutation({
    mutationFn: () => api.post(`/api/v1/permits/${permitId}/loto-workers`, {
      user_id: person?.userId, signature, lock_no: lock, verified_initials: verified,
    }),
    onSuccess: () => { setPerson(null); setLock(''); setVerified(''); setSignature(null); onSaved() },
  })
  const off = useMutation({
    mutationFn: () => api.post(`/api/v1/permits/${permitId}/loto-workers/${offId}/sign-off`,
                               { signature: offSig }),
    onSuccess: () => { setOffId(null); setOffSig(null); onSaved() },
  })

  return (
    <section className="mt-4">
      <SectionTitle className="mb-1.5">
        Authorized worker sign on/off (ENG-F601.01) · permit {permitNo}
      </SectionTitle>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[680px] text-left text-sm">
          <thead className="text-xs text-neutral-500">
            <tr>
              <th className="py-1 pr-2 font-medium">LOTO auth. worker</th>
              <th className="py-1 pr-2 font-medium">Sign-on</th>
              <th className="py-1 pr-2 font-medium">Time / date</th>
              <th className="py-1 pr-2 font-medium">Lock #</th>
              <th className="py-1 pr-2 font-medium">Verified</th>
              <th className="py-1 pr-2 font-medium">Sign-off</th>
              <th className="py-1 pr-2 font-medium">Time / date</th>
            </tr>
          </thead>
          <tbody>
            {paper.workers.length === 0 && (
              <tr><td colSpan={7} className="py-2 text-neutral-500">Nobody has signed on.</td></tr>
            )}
            {paper.workers.map((w) => (
              <tr key={w.id} className="border-t border-neutral-100 align-top">
                <td className="py-1.5 pr-2">{w.person_name}</td>
                <td className="py-1.5 pr-2">
                  <img src={w.sign_on_signature} alt={`Sign-on of ${w.person_name}`}
                       className="h-9 max-w-[130px] object-contain" />
                </td>
                <td className="py-1.5 pr-2 tabular-nums">{formatDateTime(w.signed_on_at)}</td>
                <td className="py-1.5 pr-2">{w.lock_no ?? '—'}</td>
                <td className="py-1.5 pr-2">{w.verified_initials}</td>
                <td className="py-1.5 pr-2">
                  {w.sign_off_signature
                    ? <img src={w.sign_off_signature} alt={`Sign-off of ${w.person_name}`}
                           className="h-9 max-w-[130px] object-contain" />
                    : <LinkButton onClick={() => { setOffId(w.id); setOffSig(null) }}>Sign off</LinkButton>}
                </td>
                <td className="py-1.5 pr-2 tabular-nums">
                  {w.signed_off_at ? formatDateTime(w.signed_off_at) : <span className="font-semibold text-success-700">Signed on</span>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {offId && (
        <div className="mt-2 rounded-lg border border-neutral-200 p-2.5" data-print="hide">
          <SignaturePad value={offSig} onChange={setOffSig}
                        label={`${paper.workers.find((w) => w.id === offId)?.person_name ?? ''} signs off here`} />
          <ErrorNote error={off.error} />
          <div className="mt-2 flex justify-end gap-2">
            <button type="button" className={secondaryButton} onClick={() => setOffId(null)}>Cancel</button>
            <button type="button" className={secondaryButton} disabled={!offSig || off.isPending}
                    onClick={() => { if (!off.isPending) off.mutate() }}>Sign off</button>
          </div>
        </div>
      )}

      {live && (
        <div className="mt-2 rounded-lg border border-neutral-200 p-2.5" data-print="hide">
          <p className="mb-2 text-xs text-neutral-500">
            Signing on: walk the isolation and confirm that the LOTO provides full protection, then
            initial the verification. A relief taking over the job, or anybody taking over an
            interrupted job, signs on the same way.
          </p>
          <div className="grid gap-2 sm:grid-cols-3">
            <Field label="Authorized worker" hint="Only people with a valid LOTO certificate">
              <CertifiedPersonSelect form="loto" capacity="worker" value={person}
                                     onChange={setPerson} label="Authorized worker" />
            </Field>
            <Field label="Lock #" hint="Required">
              <input className={inputClass} value={lock} onChange={(e) => setLock(e.target.value)} />
            </Field>
            <Field label="Verified (initial)">
              <input className={inputClass} value={verified} maxLength={10}
                     onChange={(e) => setVerified(e.target.value)} />
            </Field>
          </div>
          {person && (
            <div className="mt-2">
              <SignaturePad value={signature} onChange={setSignature}
                            label={`${person.name} signs on here`} />
            </div>
          )}
          <ErrorNote error={on.error} />
          <div className="mt-2 flex justify-end">
            <button type="button" className={secondaryButton}
                    disabled={!person || !lock.trim() || !verified.trim() || !signature
                      || on.isPending}
                    onClick={() => { if (!on.isPending) on.mutate() }}>
              Sign on
            </button>
          </div>
        </div>
      )}
    </section>
  )
}

// F5 `RecordActions`: the buttons of what this user may do to this record now (`_allowed`, decided by the server for
// each record). Every action opens one question, because a step such as approving is not taken back by clicking again;
// the question carries the reason field, required where the action says so.
//
// The version sent is the one the user saw when the question opened. If someone else changed the record meanwhile the
// server refuses, and the page behind the question already shows the new state.
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'

import type { ActionDef, RecordEnvelope, ResourceDef } from '../defs/types'
import { useT } from '../i18n/messages'
import { problemText } from '../i18n/problem'
import { recordKeys } from '../list/keys'
import type { SendOptions } from '../transport/send'
import { Button, Dialog, Notice, TextField } from '../ui'
import { useIntentKey } from '../form/intent'

const MAX_REASON = 2000
/** Refusals that explain nothing new: the button is simply not there. */
const SILENT = ['permission.denied', 'workflow.edge_not_allowed']

type Run = (id: string | number, body: { version?: number; _reason?: string }, options?: SendOptions) => Promise<{ readonly record?: unknown }>

export interface RecordActionsProps<TRecord extends RecordEnvelope> {
  readonly resource: ResourceDef<TRecord>
  /** The resource's generated proxy functions. */
  readonly api: object
  readonly record: TRecord
  /** The page holds changes that are not saved: a step would run on the saved record and lose them, so none runs. */
  readonly unsaved?: boolean
}

export function RecordActions<TRecord extends RecordEnvelope>({ resource, api, record, unsaved }: RecordActionsProps<TRecord>) {
  const t = useT()
  const box = useRef<HTMLDivElement>(null)
  const [asking, setAsking] = useState<{ action: ActionDef; version?: number } | null>(null)
  const [done, setDone] = useState<string | null>(null)
  // the button that opened the question is usually gone afterwards, so focus goes to what replaced it
  useEffect(() => { if (done) box.current?.focus() }, [done])
  const allowed = resource.actions.filter((a) => record._allowed?.[a.id])
  const why = [...new Set(resource.actions.map((a) => record._refusals?.[a.id]).filter((c): c is string => Boolean(c) && !SILENT.includes(c!)))]
  if (!allowed.length && !why.length && !done && !asking) return null
  return (
    <div ref={box} tabIndex={-1} role="group" aria-label={t('platform.action.group')} className="record-actions">
      {done ? <Notice tone="success">{done}</Notice> : null}
      {allowed.length ? (
        <div className="form-actions">
          {allowed.map((a, i) => (
            <Button key={a.id} variant={i === 0 ? 'primary' : 'secondary'} isDisabled={unsaved}
              onPress={() => { setDone(null); setAsking({ action: a, version: record.version }) }}>{t(a.label)}</Button>
          ))}
        </div>
      ) : null}
      {unsaved && allowed.length ? <p className="field-help">{t('platform.action.unsaved')}</p> : null}
      {why.map((code) => <p key={code} className="field-help">{t(`error.${code}`)}</p>)}
      {asking ? (
        <Question {...asking} resource={resource} api={api} id={record.id} onClose={() => setAsking(null)}
          onDone={() => { setAsking(null); setDone(t('platform.action.done', { action: t(asking.action.label) })) }} />
      ) : null}
    </div>
  )
}

function Question({ action, version, resource, api, id, onClose, onDone }: {
  action: ActionDef; version?: number; resource: ResourceDef<any>; api: object; id: string | number; onClose: () => void; onDone: () => void }) {
  const t = useT()
  const qc = useQueryClient()
  const [reason, setReason] = useState('')
  const [missing, setMissing] = useState(false)
  const key = recordKeys.get(resource.key, String(id))
  const intent = useIntentKey()
  const run = useMutation({
    mutationFn: () => {
      const call = (api as Readonly<Record<string, Run>>)[action.call]
      if (!call) throw new Error(`view.action_unknown: ${resource.key}.${action.id}`)
      const text = reason.trim()
      return call(id, { version, ...(text ? { _reason: text } : {}) }, { idempotencyKey: intent.current() })
    },
    onSuccess: ({ record }) => {
      intent.settled()
      if (record) qc.setQueryData(key, record)
      void qc.invalidateQueries({ queryKey: recordKeys.lists(resource.key) })
      onDone()
    },
    onError: (e) => {
      intent.settled(e)
      void qc.invalidateQueries({ queryKey: key })
    },
  })
  return (
    <Dialog title={t(action.label)} isOpen onOpenChange={(open) => { if (!open) onClose() }}>
      <form noValidate onSubmit={(ev) => {
        ev.preventDefault()
        if (run.isPending) return
        const empty = action.reason === 'required' && reason.trim() === ''
        setMissing(empty)
        if (!empty) run.mutate()
      }}>
        {run.isError ? <Notice tone="error">{problemText(t, run.error)}</Notice> : null}
        <TextField name="_reason" label={t('platform.action.reason')} value={reason} autoFocus maxLength={MAX_REASON}
          onChange={(v) => { setReason(v); setMissing(false) }} isRequired={action.reason === 'required'}
          error={missing ? t('error.field.required') : undefined} />
        <div className="form-actions">
          <Button type="submit" isDisabled={run.isPending}>{t(action.label)}</Button>
          <Button variant="secondary" onPress={onClose}>{t('platform.form.cancel')}</Button>
        </div>
      </form>
    </Dialog>
  )
}

import { useContext, useEffect, useState } from 'react'
import { z } from 'zod'
import type { FieldValues } from 'react-hook-form'
import { flushSync } from 'react-dom'
import { QueryClientContext } from '@tanstack/react-query'
import type { ActionOut, ActionResultRow, ActionRunBody } from '../resource/ResourceClient'
import { businessErrorOf, errorText, isStale } from '../resource/businessError'
import { ActionRefused } from '../resource/runOne'
import { ActionBar, Stack } from '../primitives/Layout'
import { Button } from '../primitives/shell'
import { Hint, Text } from '../primitives/Text'
import { FormDialog } from './FormDialog'
import { RecordSheetHostContext } from './recordSheetHost'
import { SchemaForm, type FieldSpec } from './SchemaForm'
import { resultText, type ActionHost, type RecordAction } from './recordActions'
import { useAfterAction } from './useAction'

/** What an action runs on: these records (as the person saw them), or every record the list's query matches now. */
export type ActionTarget<T> = { rows: T[] } | { query: string; expected: number }

const SHOWN = 5  // skipped / failed records listed by name in the preview; the rest counted

/** Why the one record on screen was left out, in words for it alone (a list says "changed since you selected it"). */
function whyNot(row: ActionResultRow | undefined): string {
  if (row?.code === 'entity.stale') return 'Someone else changed this record. Look at it as it is now, then try again.'
  const words = row?.reason || 'It was not done.'
  return words[0].toUpperCase() + words.slice(1)
}

/** The confirm step of a record action: the server's dry run ("10 will be marked settled, 2 skipped: why"), the
 *  action's form (or a reason), then the run; the result goes to the status row of the list or sheet it is in.
 *  `one`: it runs on the one record whose own page or sheet this is. No counts then, and a refusal is only its reason
 *  with Close; the page offered the action, so what is on screen is behind the server: it is read again. */
export function RecordActionDialog<T extends { id: number; version: number }>({ action, target, host, open, onOpenChange, onDone, one = false }: {
  action: RecordAction<T>
  target: ActionTarget<T>
  host: ActionHost<T>
  open: boolean
  onOpenChange: (open: boolean) => void
  /** After the run (the selection clears, the list reads again). */
  onDone?: () => void
  one?: boolean
}) {
  const afterAction = useAfterAction()
  const sheet = useContext(RecordSheetHostContext)
  const qc = useContext(QueryClientContext)
  const [refused, setRefused] = useState<string | null>(null)  // `one`: why it does not apply
  const [preview, setPreview] = useState<ActionOut | null>(null)
  const [error, setError] = useState<string | null>(null)
  const rows = 'rows' in target ? target.rows : []
  const n = 'rows' in target ? target.rows.length : target.expected
  const names = new Map(rows.map((r) => [r.id, host.name(r)]))
  const nameOf = (id: number) => names.get(id) ?? `#${id}`
  const body = (chosen = rows): ActionRunBody => ('rows' in target
    ? { ids: Object.fromEntries(chosen.map((r) => [String(r.id), r.version])) }
    : { query: target.query, expected: target.expected })
  useEffect(() => {
    if (!open) return  // mounted per run (its callers render it while it is open): no state to reset
    let live = true
    host.run(action.id, { ...body(), dry_run: true }).then((p) => {
      if (!live) return
      const row = p.results[0]
      if (one && row?.status !== 'done') { setRefused(whyNot(row)); void afterAction(null, {}) }
      setPreview(p)
    }, (e: unknown) => { if (live) setError(errorText(e)) })
    return () => { live = false }
  }, [open])  // eslint-disable-line react-hooks/exhaustive-deps
  const input = action.input
  const form: { schema: z.ZodType<FieldValues, FieldValues>; fields: FieldSpec[]; defaults: Record<string, unknown> } = !input
    ? { schema: z.object({}), fields: [] as FieldSpec[], defaults: {} }
    : 'reason' in input
      ? { schema: z.object({ reason: input.reason.optional
            ? z.string().trim().refine((v) => v === '' || v.length >= 3, 'At least 3 characters, or none')
            : z.string().trim().min(3, 'At least 3 characters') }),
          fields: [{ name: 'reason', label: input.reason.label, type: 'textarea', required: !input.reason.optional }] as FieldSpec[],
          defaults: { reason: '' } }
      : { schema: input.schema, fields: input.fields, defaults: input.defaults() }
  const toInput = (v: Record<string, unknown>) => (input && 'schema' in input && input.toBody ? input.toBody(v) : v)
  // A reason is the request's own field for a server action that says reason="required" (Reopen order), and part of the
  // input for one whose input names it (Undo settled): a reason-only form sends both, and each server action reads its own.
  const reasonOf = (v: Record<string, unknown>) => (input && 'reason' in input && (v.reason as string)?.trim() ? { reason: v.reason as string } : {})
  const run = async (v: Record<string, unknown>): Promise<ActionOut> => {
    const fitting = new Set(preview?.results.filter((r) => r.status === 'done').map((r) => r.id))
    const sent = host.run(action.id, { ...body(action.onlyFitting && !one ? rows.filter((r) => fitting.has(r.id)) : rows), ...reasonOf(v), input: toInput(v) })
    if (!one) return sent
    // Not done is an error here, never "0 done, 1 skipped". It no longer applies: only why. It may still (someone changed
    // another field): the form stays with what was typed, and the next press sends the version now on screen.
    try {
      const out = await sent
      const row = out.results[0]
      if (row?.status === 'done') return out
      if (row?.status === 'skipped') setRefused(whyNot(row))
      throw new ActionRefused({ ...row, reason: whyNot(row) } as ActionResultRow)
    } catch (e) {
      if (businessErrorOf(e)?.code === 'workflow.moved') setRefused(errorText(e))
      // a stale one is read again by the form itself, only what the action names where it names something
      if (isStale(e) ? action.invalidates : e instanceof ActionRefused) void afterAction(null, {})
      throw e
    }
  }
  const left = preview ? preview.results.filter((r) => r.status !== 'done') : []
  const will = preview?.counts.done ?? 0
  // Those the person's own View rows no longer hold afterwards: said before, for no list will show them again.
  const leaving = (preview?.results ?? []).filter((r) => r.status === 'done' && r.leaves_sight)
  // How the ones that fit go, when the server says it (a dry run's note per record): "2 — an 810 file to …".
  const how = [...(preview?.results ?? []).filter((r) => r.status === 'done' && r.note)
    .reduce((m, r) => m.set(r.note!, [...(m.get(r.note!) ?? []), r.id]), new Map<string, number[]>())]
  const sends = host.sends?.(action.id)
  const gone = (out: ActionOut) => !!out.results[0]?.leaves_sight
  return (
    <FormDialog open={open} onOpenChange={onOpenChange} title={action.title?.(n) ?? `${action.label}: ${one && rows[0] ? host.name(rows[0]) : `${n} ${n === 1 ? 'record' : 'records'}`}`}
      description={refused ? undefined : action.description}>
      <Stack gap={3}>
        <div data-action-preview>
          {!preview && !error && <Hint>{one ? 'Checking…' : 'Checking which of them it applies to…'}</Hint>}
          {error && <Text tone="danger">Could not check {one ? 'it' : 'them'}: {error}</Text>}
          {refused && <Text as="p" role="alert" weight="medium">{refused}</Text>}
          {preview && !refused && (
            <Stack gap={1}>
              <Text weight="medium">{will ? action.will(will) : 'It applies to none of them.'}</Text>
              {how.length > 0 && (
                <Stack as="ul" gap={0.5} aria-label="How each goes">
                  {how.map(([note, ids]) => (
                    <Text as="li" key={note} size="xs" tone="secondary">
                      {one ? `By ${note}` : `${ids.length} by ${note}`}{!one && ids.length <= SHOWN ? `: ${ids.map(nameOf).join(', ')}` : ''}
                    </Text>
                  ))}
                </Stack>
              )}
              {leaving.length > 0 && (
                <Text as="p" tone="warning">{one ? `After this you will no longer see ${nameOf(leaving[0].id)}.`
                  : `After this you will no longer see ${leaving.length === will ? (will === 1 ? 'it' : 'them') : `${leaving.length} of them`}: ${leaving.slice(0, SHOWN).map((r) => nameOf(r.id)).join(', ')}${leaving.length > SHOWN ? ` and ${leaving.length - SHOWN} more` : ''}.`}</Text>
              )}
              {sends && will > 0 && <Hint as="p">Sends {sends}.</Hint>}
              {left.length > 0 && <Text tone="secondary">{left.length} {left.length === 1 ? 'is' : 'are'} left out:</Text>}
              {left.length > 0 && (
                <Stack as="ul" gap={0.5}>
                  {left.slice(0, SHOWN).map((r) => (
                    <Text as="li" key={r.id} size="xs" tone="secondary">{nameOf(r.id)}: {r.reason}</Text>
                  ))}
                  {left.length > SHOWN && <Text as="li" size="xs" tone="muted">and {left.length - SHOWN} more</Text>}
                </Stack>
              )}
            </Stack>
          )}
        </div>
        {one && (refused || error) && (
          <ActionBar><Button type="button" variant="secondary" onClick={() => onOpenChange(false)}>Close</Button></ActionBar>
        )}
        {preview && will > 0 && !refused && (
          <SchemaForm schema={form.schema} fields={form.fields} defaultValues={form.defaults}
            submitLabel={one ? action.label : `${action.label} (${will})`} onCancel={() => onOpenChange(false)}
            onSubmit={run} invalidates={action.invalidates}
            done={(res) => {
              const out = res as ActionOut
              if (one && sheet && gone(out)) return null  // said by the list, below
              return { key: `action:${action.id}`, tone: out.counts.failed || out.results.some((r) => r.problem) ? 'warning' : 'success', text: resultText(action, out, nameOf) }
            }}
            after={(res) => {
              onOpenChange(false)
              // The form reads again only what an action names; one that names nothing changed what is on screen.
              const again = !action.invalidates
              if (one && sheet && gone(res as ActionOut)) {
                // The sheet's record cannot be read any more: it closes, and only then is the screen read again (the
                // sheet's own reads would all be refused). The list says what was done after its own "1 gone", which
                // would else cover it.
                const text = `You no longer see ${nameOf(rows[0].id)}. ${resultText(action, res as ActionOut, nameOf)}`  // first what a narrow row must not cut
                flushSync(() => sheet.close())  // at once: a sheet still there would be read too
                void Promise.resolve(again ? qc?.invalidateQueries() : undefined).then(() =>
                  sheet.say?.({ key: `action:${action.id}`, tone: 'success', text }))
              } else if (again) void afterAction(null, {})
              onDone?.()
            }} />
        )}
      </Stack>
    </FormDialog>
  )
}

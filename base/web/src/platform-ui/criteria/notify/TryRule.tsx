import { useCallback, useId, useState } from 'react'
import { ErrorMessage } from '../../patterns/ErrorMessage'
import { useLookup } from '../../patterns/useRecord'
import { Autocomplete } from '../../primitives/Autocomplete'
import { Stack } from '../../primitives/Layout'
import { Button, FormField, Input } from '../../primitives/shell'
import { Text } from '../../primitives/Text'
import type { NotificationClient, NotificationRule, NotificationTry, NotificationTryStep } from './client'

const people = (s: NotificationTryStep) => [...s.people, ...(s.external ? [`${s.external} external address${s.external === 1 ? '' : 'es'}`] : [])].join(', ')

/** One step the record passes, in words. */
function said(s: NotificationTryStep): { title: string; lines: string[] } {
  if (s.kind === 'check') return { title: s.result === null ? 'The check cannot be made' : s.result ? 'It matches: Then' : 'It does not match: Otherwise', lines: s.lines }
  const told = people(s)
  return { title: s.action === 'task' ? `Open a task for ${told || 'nobody'}` : `Send e-mail to ${told || 'nobody'}`, lines: s.note ? [`${s.note}.`] : [] }
}

/** "Try this rule": which way a real record would go now, and who would be told. Nothing is sent. The
 *  record is searched by name (or number); of a kind with no name to search, the person types its number. */
export function TryRule({ rule, client, errorMessages }: {
  rule: NotificationRule; client: NotificationClient; errorMessages: Record<string, string>
}) {
  const id = useId()
  const [record, setRecord] = useState('')
  const [state, setState] = useState<{ busy: boolean; error: unknown; got: NotificationTry | null }>({ busy: false, error: null, got: null })
  const first = useLookup(['notification-try-records', client.rules.basePath, rule.id], () => client.tryRecords(rule.id, ''))
  const find = useCallback(async (q: string) => (await client.tryRecords(rule.id, q)).items
    .map((r) => ({ value: r.id, label: r.name, hint: r.hint ?? undefined })), [client, rule.id])
  const byNumber = first.isError || first.data?.by_name === false
  const go = async (key: string) => {
    if (!key.trim() || state.busy) return
    setState({ busy: true, error: null, got: null })
    try { setState({ busy: false, error: null, got: await client.tryRule(rule.id, key.trim()) }) } catch (error) { setState({ busy: false, error, got: null }) }
  }
  const choose = (v: string) => { setRecord(v); setState({ busy: false, error: null, got: null }) }
  return (
    <Stack gap={4}>
      <Text as="p" size="sm">See which way a real record would go through the rule as it is saved, and who would be told. Nothing is sent, nothing is written.</Text>
      <form data-enter-submits className="flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); void go(record) }}>
        <FormField label="Record" htmlFor={id} className="min-w-0 flex-1 basis-56"
          hint={byNumber ? 'Its number: the Audit log shows it beside each change to the record.' : undefined}>
          {byNumber ? <Input id={id} value={record} placeholder="Its number" onChange={(e) => choose(e.target.value)} />
            : <Autocomplete id={id} aria-label="Record" value={record || null} onChange={(v) => choose(v ?? '')} loadOptions={find}
                disabled={!first.data} placeholder="Search by name or number…" emptyText="No record you may read has this name or number" />}
        </FormField>
        <Button type="submit" disabled={!record.trim() || state.busy}>{state.busy ? 'Trying…' : 'Try'}</Button>
      </form>
      <ErrorMessage error={state.error} messages={errorMessages} />
      <div role="status">
        {state.got && (
          <Stack gap={3}>
            <Text as="p" weight="semibold">{state.got.record}: {state.got.summary}</Text>
            {state.got.path.length > 0 && (
              <ol className="flex flex-col gap-2">
                {state.got.path.map((s) => {
                  const w = said(s)
                  return (
                    <li key={s.node} className="rounded-lg border border-neutral-200 px-3 py-2 text-sm">
                      <span className="font-medium text-neutral-900">Step {s.step}. {w.title}</span>
                      {w.lines.map((l) => <span key={l} className="block break-words text-neutral-700">{l}</span>)}
                    </li>
                  )
                })}
              </ol>
            )}
          </Stack>
        )}
      </div>
    </Stack>
  )
}

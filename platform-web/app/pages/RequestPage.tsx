import { Notice, RecordActions, RecordDetails, RecordForm, RecordHistory, RecordLines, useRecord, useT, type FormDef } from '@platform/web'
import { useState } from 'react'
import { useParams } from 'react-router'

import { requestsRequest, requestsRequestApi } from '../gen/requests.request.gen'
import type { RequestDto } from '../gen/types.gen'

/** A draft is a form for the person who wrote it; everything else is read, with the steps the server allows. */
export function RequestPage({ form }: { form: FormDef<RequestDto> }) {
  const t = useT()
  const { id = '' } = useParams()
  const [saved, setSaved] = useState(0)
  const [unsaved, setUnsaved] = useState(false)
  const record = useRecord(requestsRequest, requestsRequestApi, id)
  if (record.isPending) return <p>{t('app.loading')}</p>
  if (record.isError) return <Notice tone="error">{t('error.record.not_found')}</Notice>
  const r = record.data
  const draft = r.status === 'draft'
  return (
    <>
      <h1>{r.title}</h1>
      {saved === r.version ? <Notice tone="success">{t('platform.form.saved')}</Notice> : null}
      {draft && r.returnNote ? <Notice tone="info">{t('requests.returned', { who: r.returnedByName ?? '–', note: r.returnNote })}</Notice> : null}
      <RecordDetails resource={requestsRequest} record={r} fields={draft ? ['status', 'createdByName']
        : ['status', 'categoryId', 'details', 'createdByName', 'submittedAt', 'decidedByName', 'decidedAt', 'decisionNote']} />
      {r._allowed?.update ? (
        <RecordForm key={r.version} form={form} mode="update" record={r} onDirtyChange={setUnsaved}
          onSaved={(next) => setSaved(next.version)} />
      ) : draft ? <RecordDetails resource={requestsRequest} record={r} fields={['categoryId', 'details']} /> : null}
      {r._allowed?.update ? null : <RecordLines resource={requestsRequest} record={r} fields={['description', 'quantity', 'unit']} />}
      <RecordActions resource={requestsRequest} api={requestsRequestApi} record={r} unsaved={unsaved} />
      <RecordHistory resource={requestsRequest} api={requestsRequestApi} record={r} />
    </>
  )
}

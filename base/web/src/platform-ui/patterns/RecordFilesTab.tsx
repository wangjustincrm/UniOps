import { useQueryClient } from '@tanstack/react-query'
import { Download, Eye, Paperclip } from 'lucide-react'
import { useState } from 'react'
import { saveFile } from '../lib/files'
import { Callout } from '../primitives/Callout'
import { FilePicker } from '../primitives/FilePicker'
import { formatDateTime } from '../primitives/format'
import { EmptyState, ErrorLine } from '../primitives/States'
import { Muted, Text } from '../primitives/Text'
import { Button, Input } from '../primitives/shell'
import { errorText } from '../resource/businessError'
import { precheck, recordFileKind, sizeWords, type RecordFileRow, type RecordFilesCapability,
  type RecordFilesClient } from '../resource/recordFiles'
import { ConfirmAction } from './ConfirmAction'
import { FileViewer, type FileSource } from './FileViewer'
import { QueryState } from './QueryState'
import { Section } from './Section'
import { useLookup } from './useRecord'

export const recordFilesKey = (client: Pick<RecordFilesClient, 'basePath'>, id: number) =>
  ['platform-record-files', client.basePath, id] as const

/** A record's Files tab (docs/design/record-files.md §7): its files, newest first, each viewable (a PDF or a picture
 *  drawn from a blob, text as text), downloadable, replaceable and removable with a reason; one file attached at a
 *  time with an optional note. `capability` is the list's /meta answer; `change` is the record's own (/allowed
 *  `files`): whether this person may change its files now, and why not. The server decides every step. */
export function RecordFilesTab({ client, id, capability, change }: {
  client: RecordFilesClient
  id: number
  capability: RecordFilesCapability
  change?: { allowed: boolean; reason: string | null }
}) {
  const qc = useQueryClient()
  const key = recordFilesKey(client, id)
  const q = useLookup(key, () => client.list(id), { errors: 'inline' })
  const [note, setNote] = useState('')
  const [sending, setSending] = useState<string | null>(null)
  const [refused, setRefused] = useState<string | null>(null)
  const [viewing, setViewing] = useState<FileSource | null>(null)
  const [removing, setRemoving] = useState<RecordFileRow | null>(null)
  const [replacing, setReplacing] = useState<{ old: RecordFileRow; file: File } | null>(null)
  const canChange = capability.allowed && change?.allowed !== false
  const why = !capability.allowed ? null : change?.allowed === false ? change.reason : null
  const accept = capability.types.flatMap((t) => t.extensions.map((e) => `.${e}`)).join(',')
  const readAgain = () => qc.invalidateQueries({ queryKey: ['platform-record-files', client.basePath, id] })
  const readHistory = () => qc.invalidateQueries({ queryKey: ['platform-audit'] })  // the record's History lists files too

  const attach = async (file: File) => {
    setRefused(null)
    const early = precheck(file, capability)
    if (early) { setRefused(early); return }
    setSending(file.name)
    try {
      await client.upload(id, file, note.trim() || undefined)
      setNote('')
      await readAgain()
      void readHistory()
    } catch (e) {
      setRefused(`${file.name}: ${errorText(e)}`)
    } finally {
      setSending(null)
    }
  }
  const view = (f: RecordFileRow): FileSource => ({ key: `${id}:${f.id}`, title: f.name, kind: recordFileKind(f.media_type),
    load: () => client.content(id, f) })
  const download = async (f: RecordFileRow) => {
    try { saveFile(await client.content(id, f)) } catch (e) { setRefused(`${f.name}: ${errorText(e)}`) }
  }

  return (
    <Section title="Files" plain className="text-sm">
      {!capability.download && (
        <Callout tone="info" title="Names only">Your role shows the names of this record's files, not their contents.</Callout>
      )}
      {why && <Callout tone="info" title="Read only">{why}</Callout>}
      {canChange && (
        <div className="mb-3 flex flex-wrap items-end gap-2">
          <label className="flex min-w-[16rem] flex-1 flex-col gap-1 text-xs text-neutral-600">
            Note (optional)
            <Input value={note} maxLength={500} onChange={(e) => setNote(e.target.value)} aria-label="Note for the next file" />
          </label>
          <FilePicker label="File to attach" accept={accept} onFile={(f) => { void attach(f) }} disabled={sending !== null}>
            <><Paperclip className="mr-1 h-4 w-4" aria-hidden />{sending ? `Sending ${sending}…` : 'Attach a file'}</>
          </FilePicker>
          <Muted as="p" className="w-full">
            One file at a time, at most {sizeWords(capability.max_bytes)}: {capability.types.map((t) => t.label).join(', ')}.
          </Muted>
        </div>
      )}
      <ErrorLine message={refused} />
      {!q.data ? <QueryState q={q} skeleton="h-16">{() => null}</QueryState> : !q.data.length ? (
        <EmptyState title="No files" className="py-4" />
      ) : (
        <table className="w-full text-left text-sm">
          <thead className="text-xs text-neutral-500">
            <tr><th className="py-1 font-medium">Name</th><th className="font-medium">Note</th><th className="font-medium">Size</th>
              <th className="font-medium">Added</th><th className="sr-only">Actions</th></tr>
          </thead>
          <tbody>
            {q.data.map((f) => (
              <tr key={f.id} className="border-t border-neutral-100 align-top">
                <td className="py-1.5 pr-2"><Text wrap="break">{f.name}</Text></td>
                <td className="pr-2"><Text tone="soft" wrap="break">{f.note ?? '—'}</Text></td>
                <td className="whitespace-nowrap pr-2">{sizeWords(f.size)}</td>
                <td className="pr-2"><Text tone="soft">{formatDateTime(f.created_at)} · {f.created_by_name}</Text></td>
                <td className="whitespace-nowrap text-right">
                  {capability.download && recordFileKind(f.media_type) !== 'other' && (
                    <Button size="sm" variant="ghost" onClick={() => setViewing(view(f))} aria-label={`View ${f.name}`}>
                      <Eye className="h-4 w-4" aria-hidden />
                    </Button>
                  )}
                  {capability.download && (
                    <Button size="sm" variant="ghost" onClick={() => { void download(f) }} aria-label={`Download ${f.name}`}>
                      <Download className="h-4 w-4" aria-hidden />
                    </Button>
                  )}
                  {canChange && (
                    <FilePicker label={`New file for ${f.name}`} accept={accept} onFile={(file) => {
                      const early = precheck(file, capability)
                      if (early) setRefused(early); else setReplacing({ old: f, file })
                    }}>Replace…</FilePicker>
                  )}
                  {canChange && <Button size="sm" variant="ghost" onClick={() => setRemoving(f)}>Remove…</Button>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <FileViewer source={viewing} onClose={() => setViewing(null)} />
      <ConfirmAction open={removing !== null} onOpenChange={(o) => { if (!o) setRemoving(null) }}
        title={`Remove ${removing?.name ?? 'the file'}?`} confirmLabel="Remove" destructive
        description="It leaves the list; the record's History keeps who removed it, when and why."
        reason={{ label: 'Why is it removed?' }}
        onConfirm={async (reason) => {
          if (!removing) return
          await client.remove(id, removing.id, reason)
          await readAgain()
          void readHistory()
        }} />
      <ConfirmAction open={replacing !== null} onOpenChange={(o) => { if (!o) setReplacing(null) }}
        title={`Replace ${replacing?.old.name ?? 'the file'}?`} confirmLabel="Replace"
        description={replacing ? `${replacing.file.name} takes its place; the old file shows in the History as replaced.` : undefined}
        reason={{ label: 'Why is it replaced?' }}
        onConfirm={async (reason) => {
          if (!replacing) return
          await client.replace(id, replacing.old.id, replacing.file, reason)
          await readAgain()
          void readHistory()
        }} />
    </Section>
  )
}

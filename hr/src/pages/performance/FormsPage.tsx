import { useState } from 'react'
import { FileText } from 'lucide-react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Alert, Button, Card, FormField, Input, LoadingState, PageHeader, Section, Textarea } from '@uniops/shell'
import { formatDate } from '@/lib/utils'
import { type FormDefinition, type FormVersion, perfApi, useForms, useSettings } from '@/lib/performance'

/** D3: HR's four forms, built in. HR edits the texts; saving makes a new version,
 *  used by reviews started afterwards (PR-CFG-01). */
export default function FormsPage() {
  const { data, isLoading, error } = useForms()
  const [editing, setEditing] = useState<string | null>(null)
  return (
    <>
      <PageHeader title="Forms" description="HR's review forms. A review keeps the form version it started with; text changes apply to reviews started afterwards." />
      {error && <Alert tone="danger">{(error as Error).message}</Alert>}
      {isLoading ? <LoadingState /> : (
        <div className="space-y-4">
          {data?.items.map((f) => editing === f.code
            ? <FormEditor key={f.code} form={f} onClose={() => setEditing(null)} />
            : <FormCard key={f.code} form={f} onEdit={() => setEditing(f.code)} />)}
        </div>
      )}
      <NoReviewTitles />
    </>
  )
}

function FormCard({ form, onEdit }: { form: FormVersion; onEdit: () => void }) {
  const d = form.definition
  const preview = useMutation({ mutationFn: () => perfApi.formPreview(form.code) })
  const items = d.sections.filter((s) => s.type === 'competencies').flatMap((s) => s.items ?? [])
  return (
    <Card className="p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-base font-semibold text-fg">{d.name}</h2>
          <p className="text-xs text-fg-muted">Version {form.version} · {formatDate(form.created_at)} · {d.scale.length}-level scale
            {d.rounds ? ` · checkpoints at ${d.rounds.map((r) => r.label).join(', ')}` : ''}</p>
        </div>
        <div className="flex gap-2">
          <Button variant="secondary" size="sm" disabled={preview.isPending} onClick={() => preview.mutate()}><FileText className="h-3.5 w-3.5" />Print preview</Button>
          <Button variant="secondary" size="sm" onClick={onEdit}>Edit texts</Button>
        </div>
      </div>
      <p className="mt-2 text-sm text-fg-secondary">
        Rated: {items.map((i) => i.name).join(', ')}
        {d.sections.some((s) => s.type === 'kpis') ? ' · KPIs / responsibilities (weighted)' : ''}
      </p>
      {preview.error && <Alert tone="danger" className="mt-2">{(preview.error as Error).message}</Alert>}
    </Card>
  )
}

function FormEditor({ form, onClose }: { form: FormVersion; onClose: () => void }) {
  const qc = useQueryClient()
  const [d, setD] = useState<FormDefinition>(() => structuredClone(form.definition))
  const save = useMutation({
    mutationFn: () => perfApi.editForm(form.code, {
      name: d.name, title: d.title, intro: d.intro, acknowledgement: d.acknowledgement, footer: d.footer,
      scale: d.scale.map(({ value, label, description }) => ({ value, label, description })),
      sections: d.sections.map((s) => ({ key: s.key, title: s.title, prompt: s.prompt,
        items: s.items?.map(({ key, name, description }) => ({ key, name, description })) })),
    }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['perf', 'forms'] }); onClose() },
  })
  const setSection = (key: string, patch: object) =>
    setD((x) => ({ ...x, sections: x.sections.map((s) => (s.key === key ? { ...s, ...patch } : s)) }))
  return (
    <Card className="space-y-4 p-4">
      <div className="flex items-center justify-between">
        <h2 className="text-base font-semibold text-fg">Edit texts: {form.definition.name}</h2>
        <div className="flex gap-2">
          <Button variant="secondary" size="md" disabled={save.isPending} onClick={onClose}>Cancel</Button>
          <Button size="md" disabled={save.isPending} onClick={() => save.mutate()}>{save.isPending ? 'Saving…' : 'Save as new version'}</Button>
        </div>
      </div>
      {save.error && <Alert tone="danger">{(save.error as Error).message}</Alert>}
      <div className="grid gap-3 md:grid-cols-2">
        <FormField label="Name in UniOps"><Input className="w-full" value={d.name} onChange={(e) => setD({ ...d, name: e.target.value })} /></FormField>
        <FormField label="Printed title"><Input className="w-full" value={d.title} onChange={(e) => setD({ ...d, title: e.target.value })} /></FormField>
      </div>
      <FormField label="Introduction"><Textarea className="w-full" rows={2} value={d.intro} onChange={(e) => setD({ ...d, intro: e.target.value })} /></FormField>
      <Section title="Rating scale">
        {d.scale.map((lvl, i) => (
          <div key={lvl.value} className="grid gap-2 md:grid-cols-[3rem_14rem_1fr]">
            <span className="pt-2 text-sm font-medium">{lvl.value}</span>
            <Input value={lvl.label} onChange={(e) => setD({ ...d, scale: d.scale.map((s, j) => (j === i ? { ...s, label: e.target.value } : s)) })} />
            <Input value={lvl.description} placeholder="Description (rating guideline)"
              onChange={(e) => setD({ ...d, scale: d.scale.map((s, j) => (j === i ? { ...s, description: e.target.value } : s)) })} />
          </div>
        ))}
      </Section>
      {d.sections.map((s) => (
        <Section key={s.key} title={`Section: ${s.title}`}>
          <div className="grid gap-2 md:grid-cols-2">
            <Input value={s.title} onChange={(e) => setSection(s.key, { title: e.target.value })} />
            {s.prompt !== undefined && <Input value={s.prompt} onChange={(e) => setSection(s.key, { prompt: e.target.value })} />}
          </div>
          {s.items?.map((item) => (
            <div key={item.key} className="grid gap-2 md:grid-cols-[16rem_1fr]">
              <Input value={item.name} onChange={(e) => setSection(s.key, { items: s.items!.map((x) => (x.key === item.key ? { ...x, name: e.target.value } : x)) })} />
              <Textarea rows={3} value={item.description}
                onChange={(e) => setSection(s.key, { items: s.items!.map((x) => (x.key === item.key ? { ...x, description: e.target.value } : x)) })} />
            </div>
          ))}
        </Section>
      ))}
      <FormField label="Acknowledgement wording"><Textarea className="w-full" rows={2} value={d.acknowledgement} onChange={(e) => setD({ ...d, acknowledgement: e.target.value })} /></FormField>
      <FormField label="Footer"><Input className="w-full" value={d.footer} onChange={(e) => setD({ ...d, footer: e.target.value })} /></FormField>
    </Card>
  )
}

/** PR-ORG-02: job titles that never review; the next person up does. */
function NoReviewTitles() {
  const qc = useQueryClient()
  const { data } = useSettings()
  const [text, setText] = useState<string | null>(null)
  const value = text ?? (data?.no_review_titles ?? []).join(', ')
  const save = useMutation({
    mutationFn: () => perfApi.saveSettings(value.split(',').map((x) => x.trim()).filter(Boolean)),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['perf', 'settings'] }); setText(null) },
  })
  return (
    <Card className="mt-6 p-4">
      <h2 className="text-base font-semibold text-fg">Who does not review</h2>
      <p className="mt-1 text-xs text-fg-muted">
        A job title containing any of these words is skipped when finding the reviewer on the Org Chart; the next person up reviews.
      </p>
      <div className="mt-3 flex flex-wrap items-end gap-2">
        <FormField label="Job titles, comma separated"><Input className="w-96" value={value} onChange={(e) => setText(e.target.value)} /></FormField>
        <Button size="md" disabled={text === null || save.isPending} onClick={() => save.mutate()}>Save</Button>
      </div>
      {save.error && <Alert tone="danger" className="mt-2">{(save.error as Error).message}</Alert>}
    </Card>
  )
}

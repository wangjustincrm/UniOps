import { useEffect, useState, type ReactNode } from 'react'
import { PathCell } from '../primitives/PathCell'
import { Select } from '../primitives/Select'
import type { TreeKind } from '../primitives/TreeView'
import type { PathPart, TreeClient, TreeMeta, TreeNode } from '../resource/treeClient'
import { TreePicker } from './TreePicker'

const BTN = 'rounded border border-neutral-200 px-2 py-1 text-xs hover:bg-neutral-50 disabled:opacity-40'

/** One node of a tree: where it is, its name and code, and what may be done to it (for whom may change the tree).
 *  Keyed by the node and its version where it is used, so its fields start from the node it shows. */
export function TreeNodePanel({ client, meta, node, kinds, canWrite, onChanged, autoCreatedNote = 'Made automatically — to review', detail }: {
  client: TreeClient; meta: TreeMeta | undefined; node: TreeNode; kinds: Record<string, TreeKind>; canWrite: boolean
  /** What the "auto-created" mark says (the module's words: who made it). */
  autoCreatedNote?: string
  /** After a change: the node as it now is (null: gone from here). */
  onChanged: (node: TreeNode | null) => void
  /** What the module shows of the node below its own fields (e.g. a unit's members and roles). */
  detail?: ReactNode
}) {
  const [path, setPath] = useState<PathPart[]>([])
  const [name, setName] = useState(node.name ?? '')
  const [code, setCode] = useState(node.code ?? '')
  const [error, setError] = useState<string | null>(null)
  // A new node (or the same changed) mounts a new panel (its key, TreePage): the fields start from it.
  useEffect(() => {
    void client.paths([node.id]).then((p) => setPath(p[String(node.id)] ?? []), () => setPath([]))
  }, [client, node.id])
  const label = (k: string | undefined) => (k ? kinds[k]?.label ?? k : 'Node')
  // What may be added under it: the kinds that may sit under its kind, but never one a person does not add (reserved).
  const childKinds = Object.entries(meta?.kinds ?? {}).filter(([k, under]) => node.kind && under.includes(node.kind) && !meta?.reserved?.includes(k)).map(([k]) => k)
  const parentKinds = node.kind ? (meta?.kinds[node.kind] ?? []).filter(Boolean) : []
  const coded = (k: string | undefined) => !!k && !!meta?.coded && k in meta.coded
  const run = async (work: () => Promise<TreeNode | null>) => {
    setError(null)
    try { onChanged(await work()); return true } catch (e) { setError(e instanceof Error ? e.message : String(e)); return false }
  }
  const act = (text: string, work: () => Promise<TreeNode | null>, disabled = false): ReactNode => (
    <button type="button" className={BTN} disabled={!canWrite || disabled} onClick={() => void run(work)}>{text}</button>
  )
  return (
    <section aria-label={`${label(node.kind)} ${node.name ?? ''}`} className="flex flex-col gap-3 text-sm">
      <div className="flex flex-col gap-1">
        <span className="text-xs uppercase tracking-wide text-neutral-500">{label(node.kind)}</span>
        <PathCell value={path.map((p) => p.name)} max={6} />
        <div className="flex flex-wrap gap-1.5 text-xs">
          {node.active === false && <span className="rounded bg-neutral-100 px-1.5 py-0.5 text-neutral-600">Archived</span>}
          {node.auto_created && <span className="rounded bg-warning-50 px-1.5 py-0.5 text-warning-800">{autoCreatedNote}</span>}
        </div>
      </div>
      {error && <p role="alert" className="text-xs text-danger-700">{error}</p>}
      {canWrite && (
        <form data-enter-submits className="flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); void run(() => client.rename(node.id, node.version, coded(node.kind) ? { name } : { name, code })) }}>
          <label className="flex flex-col gap-1 text-xs">Name<input value={name} onChange={(e) => setName(e.target.value)} className="rounded border border-neutral-200 px-2 py-1 text-sm" /></label>
          <label className="flex flex-col gap-1 text-xs">Code<input value={code} disabled={coded(node.kind)} title={coded(node.kind) ? 'Its code is how it is found: it does not change' : undefined}
            onChange={(e) => setCode(e.target.value)} className="w-24 rounded border border-neutral-200 px-2 py-1 text-sm disabled:bg-neutral-50" /></label>
          <button type="submit" className={BTN} disabled={name.trim() === '' || (name === node.name && code === (node.code ?? ''))}>Save</button>
        </form>
      )}
      <div className="flex flex-wrap gap-2">
        {node.auto_created && act('Mark reviewed', () => client.reviewed(node.id))}
        {canWrite && parentKinds.length > 0 && (
          <TreePicker client={client} kinds={kinds} allowKinds={parentKinds} label={`Move ${node.name ?? ''} to`}
            refuse={(n) => (n.id === node.id ? 'Not under itself' : null)}
            onPick={(p) => void run(() => client.move(node.id, p.id))}
            trigger={<button type="button" className={BTN}>Move to…</button>} />
        )}
        {node.active === false ? act('Activate', () => client.activate(node.id)) : act('Archive', () => client.deactivate(node.id))}
      </div>
      {canWrite && childKinds.length > 0 && node.active !== false && (
        <AddChild kinds={childKinds} meta={meta} label={label} onAdd={(body) => run(async () => { await client.add({ parent_id: node.id, ...body }); return node })} />
      )}
      {detail && <div className="border-t border-neutral-100 pt-3">{detail}</div>}
    </section>
  )
}

export type NewChild = { kind: string; name: string | null; code: string | null; ref: string | null }

/** The form that adds a node under another: its kind (of those allowed), and what says which node it is — a code from
 *  the list (a coded kind, its name then optional), what it is the node of (a choice, or typed: a partner, a GLN; its
 *  name then optional), or its name. Choosing another kind starts the form again (nothing of the last kind is sent). */
export function AddChild({ kinds, meta, label, onAdd, title = 'Add under it' }: {
  kinds: string[]; meta: TreeMeta | undefined; label: (k: string) => string; onAdd: (body: NewChild) => Promise<boolean>
  /** The form's label ("Add under it"; at the top level: "Add at the top level"). */
  title?: string
}) {
  const empty = (kind: string): NewChild => ({ kind, name: '', code: null, ref: null })
  const [draft, setDraft] = useState<NewChild>(() => empty(kinds[0]))
  const kind = kinds.includes(draft.kind) ? draft.kind : kinds[0]
  const coded = !!meta?.coded && kind in meta.coded
  // A coded kind: its code chosen from the list, or typed when any code goes (null: a unit's own code)
  const codes = coded ? meta!.coded![kind] : null
  const typedCode = coded && codes === null
  const ref = meta?.refs?.[kind]
  const named = (draft.name ?? '').trim() !== ''
  const ready = typedCode ? !!(draft.code ?? '').trim() && named : codes ? !!draft.code : ref ? !!(draft.ref ?? '').trim() : named
  const what = label(kind).toLowerCase()
  return (
    <form data-enter-submits className="flex flex-wrap items-end gap-2 border-t border-neutral-100 pt-3" onSubmit={(e) => {
      e.preventDefault()
      void onAdd({ kind, name: named ? draft.name!.trim() : null, code: coded ? (draft.code ?? '').trim() || null : null, ref: ref ? (draft.ref ?? '').trim() : null })
        .then((ok) => { if (ok) setDraft(empty(kind)) })  // refused: what was typed stays
    }}>
      <label className="flex flex-col gap-1 text-xs">{title}
        <span className="flex flex-wrap gap-1">
          {kinds.length > 1 && kinds.map((k) => (
            <button key={k} type="button" aria-pressed={kind === k} onClick={() => setDraft(empty(k))}
              className={kind === k ? 'rounded bg-primary-50 px-2 py-1 text-primary-800' : 'rounded px-2 py-1 hover:bg-neutral-50'}>{label(k)}</button>
          ))}
          {codes && <Select aria-label={`Code of the new ${what}`} value={draft.code} onChange={(code) => setDraft({ ...draft, code })}
            options={codes.map((c) => ({ value: c, label: c }))} />}
          {typedCode && <input aria-label={`Code of the new ${what}`} value={draft.code ?? ''} placeholder="Code"
            onChange={(e) => setDraft({ ...draft, code: e.target.value })} className="w-24 rounded border border-neutral-200 px-2 py-1 text-sm" />}
          {ref && (ref.options
            ? <Select aria-label={`${ref.label} of the new ${what}`} value={draft.ref} onChange={(r) => setDraft({ ...draft, ref: r })} options={ref.options} />
            : <input aria-label={`${ref.label} of the new ${what}`} value={draft.ref ?? ''} onChange={(e) => setDraft({ ...draft, ref: e.target.value })}
              className="rounded border border-neutral-200 px-2 py-1 text-sm" />)}
          <input aria-label={`Name of the new ${what}`} value={draft.name ?? ''} placeholder={(codes && !typedCode) || ref ? 'Name (optional)' : 'Name'}
            onChange={(e) => setDraft({ ...draft, name: e.target.value })} className="rounded border border-neutral-200 px-2 py-1 text-sm" />
        </span>
      </label>
      <button type="submit" className={BTN} disabled={!ready}>Add {what}</button>
    </form>
  )
}

import { ArrowLeft, ArrowRight, ChevronDown, ChevronUp, Copy, Pencil, Plus, Split, Trash2 } from 'lucide-react'
import { HelpTip } from '../../help'
import { cn } from '../../lib/cn'
import { DropdownMenu, type MenuItem } from '../../primitives/DropdownMenu'
import { Button } from '../../primitives/shell'
import type { StepHost } from './stepHost'
import { addStep, duplicateStep, earlierWhy, isRefused, laterWhy, moveEarlier, moveLater, type Edited, type NewStep, type Outlet, type StepNode } from './stepModel'
import { actionTitle, BRANCH_LABEL, CHECK_HELP, CHECK_TITLE, criteriaWords, hasCriteria, stepName } from './stepWords'

// What a step looks like, the same on the canvas and in the outline: its head (name, Expand, Help, Actions), its words,
// and the + at a way out. `nopan`: React Flow leaves the pointer alone there.

const LINK = 'nopan inline-flex items-center gap-0.5 rounded text-sm font-medium text-primary-700 hover:underline focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-primary-600'
/** A card shows this many lines of a check's criteria, then "+N more". */
export const LINES_SHOWN = 3
const why = (e: Edited): string | undefined => (isRefused(e) ? e.refused : undefined)

/** The + at a way out: what may come next. What was there already comes after the new step. */
export function AddStep({ at, host, after, words }: { at: Outlet; host: StepHost; after: string; /** With its words (an empty way in the outline); else the round +. */ words?: boolean }) {
  // `opensDialog`: the focus goes to the new step, not back to the +.
  const item = (label: string, icon: MenuItem['icon'], hint: string, step: NewStep): MenuItem => {
    const no = why(addStep(host.steps, at, step))
    return { label, icon, hint, onSelect: () => host.add(at, step), opensDialog: true, disabled: !!no, disabledReason: no }
  }
  const items = [
    item(CHECK_TITLE, <Split className="h-4 w-4 shrink-0 self-start mt-0.5" aria-hidden />, 'Go one way when a record matches, another when it does not.', { kind: 'check' }),
    ...host.kinds.map((k) => item(k.label, k.icon, k.help, { kind: 'action', action: k.key, config: k.first })),
  ]
  const label = `Add a step: ${after}`
  return (
    <DropdownMenu label="What comes next?" items={items} trigger={words ? (
      <Button type="button" size="sm" variant="secondary" aria-label={label}><Plus className="h-4 w-4" aria-hidden />Add a step</Button>
    ) : (
      <button type="button" aria-label={label} title="Add a step here"
        className="nopan flex h-6 w-6 items-center justify-center rounded-full border-2 border-white bg-primary-600 text-white shadow hover:bg-primary-700 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-600">
        <Plus className="h-3.5 w-3.5" aria-hidden />
      </button>
    )} />
  )
}

/** Where a way out leads from, for its +: "Then, after Check if Stage is Open". */
export const outletName = (n: StepNode, at: Outlet, host: StepHost): string => `${BRANCH_LABEL[at.branch]}, after ${stepName(n, host.fields, host.kinds)}`

function stepItems(n: StepNode, host: StepHost): MenuItem[] {
  const dup = why(duplicateStep(host.steps, n.id))
  const early = earlierWhy(host.steps, n.id) ?? why(moveEarlier(host.steps, n.id))
  const late = laterWhy(host.steps, n.id) ?? why(moveLater(host.steps, n.id))
  const icon = 'h-4 w-4 shrink-0'
  const known = n.kind === 'check' || host.kinds.some((k) => k.key === n.action)
  return [
    { label: n.kind === 'check' ? 'Edit criteria' : 'Edit', icon: <Pencil className={icon} />, onSelect: () => host.edit(n.id), opensDialog: true,
      disabled: !known, disabledReason: known ? undefined : 'This action is no longer offered: remove it.' },
    { label: 'Duplicate', icon: <Copy className={icon} />, onSelect: () => host.duplicate(n.id), opensDialog: true, disabled: !!dup, disabledReason: dup,
      hint: n.kind === 'check' ? 'With its Then steps, tried when this check does not match.' : undefined },
    { label: 'Move earlier', icon: <ArrowLeft className={icon} />, onSelect: () => host.earlier(n.id), opensDialog: true, disabled: !!early, disabledReason: early ?? undefined },
    { label: 'Move later', icon: <ArrowRight className={icon} />, onSelect: () => host.later(n.id), opensDialog: true, disabled: !!late, disabledReason: late ?? undefined },
    { label: 'Remove', icon: <Trash2 className={cn(icon, 'text-danger-700')} />, onSelect: () => host.remove(n.id), opensDialog: true, tone: 'destructive', separated: true },
  ]
}

/** A step's name and what can be done with it. */
export function StepHead({ node, host }: { node: StepNode; host: StepHost }) {
  const open = host.isOpen(node)
  const kind = node.kind === 'action' ? host.kinds.find((k) => k.key === node.action) : undefined
  const title = node.kind === 'check' ? CHECK_TITLE : actionTitle(node, host.kinds)
  const name = stepName(node, host.fields, host.kinds)
  const help = node.kind === 'check' ? CHECK_HELP : kind?.help
  return (
    <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
      <span className="flex min-w-0 items-center gap-1.5 text-sm font-semibold text-neutral-900" data-step-title>
        {kind?.icon && <span aria-hidden className="shrink-0 text-neutral-600">{kind.icon}</span>}{title}
      </span>
      {/* together: under a long name they come as one line */}
      <span className="flex flex-1 items-center gap-2">
      <button type="button" className={LINK} aria-expanded={open} aria-label={`${open ? 'Collapse' : 'Expand'}: ${name}`} onClick={() => host.toggle(node)}>
        {open ? 'Collapse' : 'Expand'}{open ? <ChevronUp className="h-3.5 w-3.5" aria-hidden /> : <ChevronDown className="h-3.5 w-3.5" aria-hidden />}
      </button>
      {help && (
        <HelpTip entry={{ title, body: help }} label={`Help: ${title}`} className={cn(LINK, 'underline')}>Help</HelpTip>
      )}
      {!host.readOnly && (
        <span className="nopan ml-auto">
          <DropdownMenu label={`Actions: ${name}`} align="end" items={stepItems(node, host)}
            trigger={<Button type="button" size="sm" variant="secondary" aria-label={`Actions: ${name}`} className="h-7 gap-1 px-2 text-sm">
              Actions<ChevronDown className="h-3.5 w-3.5" aria-hidden /></Button>} />
        </span>
      )}
      </span>
    </div>
  )
}

/** What a step says: a check's criteria line by line, an action's config in words. */
export function StepBody({ node, host }: { node: StepNode; host: StepHost }) {
  const problems = host.problems.get(node.id) ?? []
  return (
    <div className="flex flex-col gap-2">
      {node.kind === 'check' ? <CheckWords node={node} host={host} /> : <ActionWords node={node} host={host} />}
      {problems.length > 0 && (
        <ul className="flex flex-col gap-0.5 text-sm text-warning-800" data-step-problems>{problems.map((p) => <li key={p}>{p}</li>)}</ul>
      )}
    </div>
  )
}

function CheckWords({ node, host }: { node: Extract<StepNode, { kind: 'check' }>; host: StepHost }) {
  const { lead, join, lines } = criteriaWords(node.criteria, host.fields)
  const none = !hasCriteria(node.criteria)
  if (!host.isOpen(node)) {
    return <p className="truncate text-sm text-neutral-700">{none ? 'No criteria yet' : `${lead ? 'None of: ' : ''}${lines[0]}${lines.length > 1 ? ` (+${lines.length - 1} more)` : ''}`}</p>
  }
  const all = host.showsAll(node.id)
  const shown = all ? lines : lines.slice(0, LINES_SHOWN)
  const hidden = lines.length - shown.length
  return (
    <>
      <div className="rounded-md bg-neutral-100 px-2.5 py-2 text-sm leading-snug text-neutral-800" data-step-criteria>
        {none ? <p className="text-neutral-600">No criteria yet. Say which records this is for.</p> : (
          <>
            {lead && <p className="font-medium">{lead}</p>}
            {shown.map((l, i) => (
              <div key={i}>
                {i > 0 && <p className="my-0.5 text-sm font-semibold text-neutral-500">{join}</p>}
                <p className="break-words">{l}</p>
              </div>
            ))}
            {lines.length > LINES_SHOWN && (
              <p className="mt-1.5 flex items-center gap-2">
                {hidden > 0 && <span className="text-neutral-600">+{hidden} more</span>}
                <button type="button" className={LINK} aria-expanded={all} onClick={() => host.toggleAll(node.id)}>{all ? 'Show less' : 'Show all'}</button>
              </p>
            )}
          </>
        )}
      </div>
      {!host.readOnly && <EditButton onClick={() => host.edit(node.id)} name={stepName(node, host.fields, host.kinds)}>Edit criteria</EditButton>}
    </>
  )
}

function ActionWords({ node, host }: { node: Extract<StepNode, { kind: 'action' }>; host: StepHost }) {
  const kind = host.kinds.find((k) => k.key === node.action)
  const open = host.isOpen(node)
  return (
    <>
      <p className={cn('text-sm font-medium text-neutral-800', open ? 'break-words' : 'line-clamp-2')} data-step-says>
        {kind ? kind.describe(node.config) : 'Nothing is done here any more.'}
      </p>
      {open && kind && <p className="text-sm text-neutral-600">{kind.help}</p>}
      {open && kind && !host.readOnly && <EditButton onClick={() => host.edit(node.id)} name={stepName(node, host.fields, host.kinds)}>Edit</EditButton>}
    </>
  )
}

function EditButton({ onClick, name, children }: { onClick: () => void; name: string; children: string }) {
  return (
    <Button type="button" size="sm" variant="secondary" className="nopan h-8 w-fit text-sm" onClick={onClick} aria-label={`${children}: ${name}`}>
      <Pencil className="h-3.5 w-3.5" aria-hidden />{children}
    </Button>
  )
}

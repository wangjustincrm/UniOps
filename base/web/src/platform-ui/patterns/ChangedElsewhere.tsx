import { Callout } from '../primitives/Callout'
import { Button } from '../primitives/shell'

/** Said in a form whose record changed (someone else, or one of your own steps) while it has unsaved input (useEditVersion). */
export function ChangedElsewhere({ onReload, changed = [] }: { onReload: () => void; changed?: string[] }) {
  return (
    <Callout tone="warning" title="This record changed meanwhile" label="Changed elsewhere">
      <span>{changed.length > 0 ? `Changed: ${changed.join(', ')}.` : 'The fields you can edit here are as they were; something else in the record changed.'}</span>
      <span>Your changes are still here, but saving them is refused until you take the new version.</span>
      <span><Button type="button" size="sm" variant="secondary" onClick={onReload}>Reload (discards yours)</Button></span>
    </Callout>
  )
}

/** After a refused save (the record had moved): the form took the new version by itself, for it changed none of its
 *  fields. What was typed is still not saved, so it says that. */
export function SaveAgain() {
  return <Callout tone="info" label="Not saved yet">The record had changed meanwhile, but none of the fields here. Your changes are still here: save again.</Callout>
}

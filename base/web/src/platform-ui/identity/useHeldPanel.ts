import { useRef } from 'react'
import { useNotices } from '../patterns/notices'
import { ask } from '../primitives/ask'
import type { ScopeState } from './accessModel'
import type { PanelState } from './ScopePanel'

/** What a ScopePanel holds, for whoever closes it: closing (Escape, ×, Close) never loses it. A finished change goes
 *  into the unsaved changes; an unfinished one is dropped only when the person says so. */
export function useHeldPanel() {
  const held = useRef<PanelState>({ value: null, dirty: false })
  const { notify } = useNotices()
  const clear = () => { held.current = { value: null, dirty: false } }
  /** Whether the panel may close now. `keep` takes a finished change; `what` names it ("Contact › Edit rows"). */
  const leave = async (keep: (value: ScopeState) => void, what: string): Promise<boolean> => {
    const { value, dirty } = held.current
    if (dirty && value) {
      keep(value)
      notify({ tone: 'info', text: `${what}: kept in your unsaved changes.`, key: 'access-panel' })
    } else if (dirty && !(await ask({ title: 'Drop this unfinished condition?', description: 'It is not complete, so it cannot be kept.',
      confirmLabel: 'Drop it', cancelLabel: 'Keep editing', destructive: true }))) return false
    clear()
    return true
  }
  return { onState: (s: PanelState) => { held.current = s }, clear, leave }
}

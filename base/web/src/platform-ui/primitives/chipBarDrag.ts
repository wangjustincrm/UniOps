import { useState } from 'react'

/** The MIME type a dragged chip carries (its id): a chip of the bar's reorderable kind. */
export const CHIP_DRAG = 'text/x-group'

/** A drop target that holds while a drag passes over its children (dragleave fires for each one). */
export function useDropHover() {
  const [depth, setDepth] = useState(0)
  return {
    over: depth > 0,
    reset: () => setDepth(0),
    bind: { onDragEnter: () => setDepth((d) => d + 1), onDragLeave: () => setDepth((d) => Math.max(0, d - 1)) },
  }
}

/** Whether a drag carries a chip of the bar (not a column header, not a file). */
export const carriesChip = (types: readonly string[]) => types.includes(CHIP_DRAG)

/** A long list of values for a chip: the first `max`, then "+n" (the whole list goes in the title). */
export function shortList(values: string[], max = 2): { text: string; title?: string } {
  if (values.length <= max) return { text: values.join(', ') }
  return { text: `${values.slice(0, max).join(', ')}, +${values.length - max}`, title: values.join(', ') }
}

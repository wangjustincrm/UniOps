// Composition of this deployment's screens: the one place that knows which module adds what to which placement.
// Removing a module is removing its lines here; the other modules do not change.
import { extendPlacement } from '@platform/web'

import { categoryPagePlacement } from './catalog'
import { categoryNotes } from './notes'

export const categoryPage = extendPlacement(categoryPagePlacement, [categoryNotes])

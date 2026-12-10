// Composition of this deployment's screens: the one place that knows which module adds what to which placement.
// Removing a module is removing its lines here; the other modules do not change.
import { extendPlacement } from '@platform/web'

import { categoryPagePlacement, categoryPickerPlacement } from './catalog'
import { categoryNotes } from './notes'
import { defineRequestForm } from './requests'

export const categoryPage = extendPlacement(categoryPagePlacement, [categoryNotes])
/** A request picks its category from catalog's own list. `catalog` checks again on the server that it is active. */
export const requestForm = defineRequestForm({ placement: categoryPickerPlacement, fixed: { active: true } })

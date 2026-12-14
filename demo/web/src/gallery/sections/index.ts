// Every gallery section, in the order the page shows them. A new section is added here.
import type { GallerySection } from '../types'
import { actions } from './actions'
import { cells } from './cells'
import { feedback } from './feedback'
import { forms } from './forms'
import { help } from './help'
import { layout } from './layout'
import { records } from './records'
import { tables } from './tables'
import { theme } from './theme'

export const SECTIONS: GallerySection[] = [theme, layout, feedback, actions, forms, cells, tables, records, help]

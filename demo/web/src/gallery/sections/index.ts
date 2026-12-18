// Every gallery section, in the order the page shows them. A new section is added here.
import type { GallerySection } from '../types'
import { actions } from './actions'
import { cells } from './cells'
import { charts } from './charts'
import { feedback } from './feedback'
import { forms } from './forms'
import { frame } from './frame'
import { help } from './help'
import { identity } from './identity'
import { layout } from './layout'
import { live } from './live'
import { matrix } from './matrix'
import { records } from './records'
import { rules } from './rules'
import { tables } from './tables'
import { theme } from './theme'

export const SECTIONS: GallerySection[] = [theme, frame, layout, feedback, actions, forms, cells, tables, records, live, charts, matrix, rules, identity, help]

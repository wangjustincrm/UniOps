// A placement that declares fixed params requires their values; one that declares none accepts none.
import { ListView, RefPicker } from '@platform/web'

import { categoryPagePlacement, categoryPanelPlacement, categoryPickerPlacement } from '../app/catalog'

const pick = { label: 'x', value: null, onChange: () => {} }
export const ok = [
  <ListView key="1" placement={categoryPagePlacement} label="x" />,
  <ListView key="2" placement={categoryPanelPlacement} fixed={{ active: true }} label="x" />,
  <RefPicker key="3" placement={categoryPickerPlacement} fixed={{ active: true }} {...pick} />,
]
export const refused = [
  // @ts-expect-error the declared value is missing
  <ListView key="1" placement={categoryPanelPlacement} label="x" />,
  // @ts-expect-error this placement declares no fixed params
  <ListView key="2" placement={categoryPagePlacement} fixed={{ active: true }} label="x" />,
  // @ts-expect-error the picker's declared value is missing
  <RefPicker key="3" placement={categoryPickerPlacement} {...pick} />,
  // @ts-expect-error an undeclared param
  <RefPicker key="4" placement={categoryPickerPlacement} fixed={{ code: 'A' }} {...pick} />,
]

import { useLookup, useRefresh } from '@/platform-ui'
import { fetchSection, type Days, type OverviewPeriod, type Section } from './sectionsApi'

/** One section of Home, read on its own (a slow section does not hold up the others). */
export function useSection<S extends Section>(section: S, period: OverviewPeriod, days: Days | null) {
  const key = ['sales', 'reports', 'sections', section, period, days?.from ?? '', days?.to ?? '']
  const q = useLookup(key, () => fetchSection(section, period, days), { errors: 'inline', staleTime: 60_000 })
  useRefresh(q, { queryKey: key, compare: () => ({ text: null }) })
  return q
}

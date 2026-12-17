import { DeltaBadge, LineChart, RollupChart, Stack, StackedBarChart, Text, type BarColumn, type RollupClient, type RollupLevel } from '@uniops/base-ui'
import type { GallerySection } from '../types'
import { Sample } from '../Sample'

// Charts on made-up numbers, and a roll-up on a small tree kept here: Retail › Loblaws, Sobeys; Online; Food service.

const WEEKS = Array.from({ length: 12 }, (_, i) => ({ key: `w${i + 1}`, label: `Week ${i + 1}`, tick: `W${i + 1}` }))
const BARS: BarColumn[] = WEEKS.map((w, i) => ({ ...w, highlight: i >= 9,
  values: { retail: 40 + ((i * 7) % 23), online: 12 + ((i * 5) % 11), food: 8 + ((i * 3) % 6) } }))
const STREAMS = [{ key: 'retail', label: 'Retail' }, { key: 'online', label: 'Online' }, { key: 'food', label: 'Food service' }]

const ACTIVE = [{ value: true, label: 'Active' }, { value: false, label: 'On hold' }]
const m = (active: number, held: number) => ({ count: active + held, sums: {}, split: [{ value: true, count: active }, { value: false, count: held }] })
const LEVELS: Record<string, RollupLevel> = {
  top: { parent: null, every_node: true, split_field: 'active', withheld: null, here: null, total: m(34, 6), unfiled: m(3, 1),
    rows: [{ id: 1, name: 'Retail', kind: 'channel', more: true, ...m(21, 4) }, { id: 2, name: 'Online', kind: 'channel', more: false, ...m(9, 0) },
      { id: 3, name: 'Food service', kind: 'channel', more: false, ...m(4, 2) }] },
  1: { parent: { id: 1, name: 'Retail' }, every_node: true, split_field: 'active', withheld: null, here: m(2, 0), total: m(21, 4), unfiled: m(3, 1),
    rows: [{ id: 4, name: 'Loblaws', kind: 'account', more: false, ...m(12, 1) }, { id: 5, name: 'Sobeys', kind: 'account', more: false, ...m(7, 3) }] },
}
const companies: RollupClient = {
  path: '/gallery/companies-by-channel',
  level: async (parent) => { await new Promise((r) => setTimeout(r, 80)); return LEVELS[parent ?? 'top'] },
}

export const charts: GallerySection = {
  id: 'charts',
  title: 'Charts and measures',
  intro: 'Small charts for a Home page or a report: each draws in SVG at the width it is given, can be read by keyboard '
    + '(Tab to the chart, then the arrow keys), shows a tooltip on hover or focus, and gives its numbers as a table to a '
    + 'screen reader. Colours are fixed per series, so a series keeps its colour from chart to chart.',
  shows: ['StackedBarChart', 'LineChart', 'DeltaBadge', 'RollupChart'],
  Demo: () => (
    <Stack gap={4}>
      <Sample name="StackedBarChart" use="Totals per period split by a few series (up to eight); the last three weeks shaded as the period chosen. With onOpen a bar is a button and a segment opens its series">
        <StackedBarChart label="Orders per week by channel" series={STREAMS} columns={BARS} onOpen={() => {}} />
      </Sample>
      <Sample name="LineChart" use="A few series over the same points, e.g. this year against last year; a missing value breaks the line">
        <LineChart label="Orders per week" points={WEEKS} series={[
          { key: 'now', label: 'This year', values: BARS.map((c) => c.values.retail + c.values.online + c.values.food) },
          { key: 'last', label: 'Last year', values: BARS.map((c, i) => (i === 4 ? null : Math.round((c.values.retail + c.values.online) * 0.9))) },
        ]} />
      </Sample>
      <Sample name="DeltaBadge" use="Beside a number: the change against a period before it, green up and red down (invert when down is good), read aloud in words">
        <Stack gap={1}>
          <Text size="sm">Orders 1,284 <DeltaBadge current={1284} base={1150} label="vs LY" title="last year" /></Text>
          <Text size="sm">Returns 37 <DeltaBadge current={37} base={52} label="vs LY" title="last year" invert /></Text>
          <Text size="sm">New channel 12 <DeltaBadge current={12} base={0} label="vs LY" title="last year" /></Text>
        </Stack>
      </Sample>
      <Sample name="RollupChart" use="Records counted over a tree, one level at a time, by the server (only the rows the person could open, each once per node). Open Retail to go down a level; the path leads back">
        <RollupChart client={companies} label="Companies per channel" records="companies" record="company" node="channel" split={ACTIVE} />
      </Sample>
    </Stack>
  ),
}

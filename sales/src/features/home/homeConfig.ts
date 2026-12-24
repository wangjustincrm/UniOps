import { formatMoney, formatNumber } from '@/platform-ui'
import type { Kpis, OverviewPeriod } from './overviewApi'
import { moneyNumber, moneyText } from './overviewLinks'

// Home's set choices: its periods and its KPI cards.

export const PERIODS: { value: OverviewPeriod; label: string; prev: string; prevLong: string }[] = [
  { value: 'this_week', label: 'This week', prev: 'vs LW', prevLong: 'the same days last week' },
  { value: 'last_week', label: 'Last week', prev: 'vs prior wk', prevLong: 'the week before' },
  { value: 'last_4_weeks', label: 'Last 4 weeks', prev: 'vs prior 4 wk', prevLong: 'the 4 weeks before' },
  { value: 'this_month', label: 'This month', prev: 'vs LM', prevLong: 'the same days last month' },
  { value: 'ytd', label: 'Year to date', prev: '', prevLong: '' },
  { value: 'custom', label: 'Custom', prev: 'vs prior', prevLong: 'the same number of days before' },
]

/** One KPI: its text this period, and its number in each of the three (null: not comparable, e.g. several currencies). */
export interface Kpi {
  key: string
  label: string
  text: (k: Kpis) => string
  num: (k: Kpis) => number | null
}

export const SELL_IN_KPIS: Kpi[] = [
  { key: 'value', label: 'Sell-in value', text: (k) => moneyText(k.sell_in), num: (k) => moneyNumber(k.sell_in) },
  { key: 'orders', label: 'Orders', text: (k) => formatNumber(k.sell_in.orders), num: (k) => k.sell_in.orders },
  { key: 'ea', label: 'Units (EA)', text: (k) => formatNumber(k.sell_in.ea), num: (k) => k.sell_in.ea },
  { key: 'cases', label: 'Cases', text: (k) => formatNumber(Math.round(k.sell_in.cases)), num: (k) => k.sell_in.cases },
]
export const ONLINE_KPIS: Kpi[] = [
  { key: 'value', label: 'Online sales', text: (k) => moneyText(k.online), num: (k) => moneyNumber(k.online) },
  { key: 'orders', label: 'Online orders', text: (k) => formatNumber(k.online.orders), num: (k) => k.online.orders },
  { key: 'aov', label: 'AOV', text: (k) => (k.online.aov == null ? '—' : formatMoney(k.online.aov)),
    num: (k) => (k.online.aov == null ? null : Number(k.online.aov)) },
  { key: 'ea', label: 'Online units (EA)', text: (k) => formatNumber(k.online.ea), num: (k) => k.online.ea },
  { key: 'customers', label: 'Customers', text: (k) => formatNumber(k.online.customers), num: (k) => k.online.customers },
  { key: 'new', label: 'New customers', text: (k) => formatNumber(k.online.new_customers), num: (k) => k.online.new_customers },
]


// A task's due day in words and in My tasks' groups. Days are "YYYY-MM-DD" strings, compared as calendar days (never
// through `new Date` of the string: in a zone west of UTC it would be the day before).

const dayNumber = (day: string): number => {
  const [y, m, d] = day.split('-').map(Number)
  return Date.UTC(y, m - 1, d) / 86_400_000
}

/** Days from `today` to `due`: 0 today, 1 tomorrow, -2 two days late. */
export const daysUntil = (due: string, today: string): number => dayNumber(due) - dayNumber(today)

export type DueGroup = 'overdue' | 'today' | 'week' | 'later' | 'none'
export const DUE_GROUPS: { key: DueGroup; label: string }[] = [
  { key: 'overdue', label: 'Overdue' }, { key: 'today', label: 'Today' }, { key: 'week', label: 'This week' },
  { key: 'later', label: 'Later' }, { key: 'none', label: 'No date' },
]

export function dueGroup(due: string | null, today: string): DueGroup {
  if (!due) return 'none'
  const n = daysUntil(due, today)
  return n < 0 ? 'overdue' : n === 0 ? 'today' : n <= 7 ? 'week' : 'later'
}

/** "Due today", "Due tomorrow", "Due in 3 days", "1 day late", "No due date". */
export function dueText(due: string | null, today: string): string {
  if (!due) return 'No due date'
  const n = daysUntil(due, today)
  if (n === 0) return 'Due today'
  if (n === 1) return 'Due tomorrow'
  if (n > 1) return `Due in ${n} days`
  return `${-n} day${n === -1 ? '' : 's'} late`
}

/** The day `days` after `day` (before, when negative): "YYYY-MM-DD", counted in calendar days. */
export function addDays(day: string, days: number): string {
  const [y, m, d] = day.split('-').map(Number)
  return new Date(Date.UTC(y, m - 1, d + days)).toISOString().slice(0, 10)
}

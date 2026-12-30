// The fixed categories of a Travel Expense claim (OA.md §4.3). A line keeps its
// category as a "[Meals-Lunch] " prefix of its description; the form, the edit
// form and the claim page all read it back here.

export const TRV_CATEGORIES = [
  { key: 'Transportation', label: 'Transportation', mealKey: null },
  { key: 'Hotel',          label: 'Hotel / Accommodation', mealKey: null },
  { key: 'Meals-Breakfast',label: 'Meals — Breakfast', mealKey: 'meal_breakfast_limit' },
  { key: 'Meals-Lunch',    label: 'Meals — Lunch',     mealKey: 'meal_lunch_limit' },
  { key: 'Meals-Dinner',   label: 'Meals — Dinner',    mealKey: 'meal_dinner_limit' },
  { key: 'Incidental',     label: 'Incidental',        mealKey: 'meal_incidental_limit' },
  { key: 'Other',          label: 'Other',             mealKey: null },
]

/** A stored line description → its category and the text the user typed.
 *  Without a known prefix: Other, with the text intact. */
export function splitCategory(stored: string): { category: string; description: string } {
  const m = /^\[([^\]]+)\]\s*(.*)$/.exec(stored)
  return m && TRV_CATEGORIES.some((c) => c.key === m[1])
    ? { category: m[1], description: m[2] }
    : { category: 'Other', description: stored }
}

/** The description as it is stored on the claim line. */
export function withCategory(category: string, description: string): string {
  return `[${category}] ${description}`.trim()
}

/** Total (tax included) of each category that has lines, in the form's order
 *  (TRV-007). */
export function categoryTotals(
  lines: { category: string; total_amount: string | number }[],
): { key: string; label: string; total: number }[] {
  return TRV_CATEGORIES.flatMap(({ key, label }) => {
    const own = lines.filter((l) => l.category === key)
    return own.length
      ? [{ key, label, total: own.reduce((s, l) => s + (Number(l.total_amount) || 0), 0) }]
      : []
  })
}

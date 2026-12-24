// What a person clicks to open a row's record sheet (shared by the e2e scripts).
// Since records stage 3 (2026-11-27) a row's own reference (SMP-1030) is a link to the record's tab, so clicking it
// opens a tab, not the sheet. A row opens from a plain cell (desktop: its Customer PO "1030"); on a phone, from its card.
export const rowOpener = (page, phone, ref = 'SMP-1030', cell = '1030') => phone
  ? page.locator('[data-row-card]', { hasText: ref }).first()
  : page.locator('table tbody tr', { hasText: ref }).first().getByText(cell, { exact: true })

// A column's ▾ menu is in its header's expanded tools (headers v7, 2026-11-30): point at the header first, as a person does.
// The header is found by its name (the hidden tools are not in the accessibility tree until it opens), in the shown tab only
// (other tabs stay mounted, hidden).
export async function openColumnMenu(page, column) {
  const exact = new RegExp(`^${column.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}$`, 'i')
  const th = page.locator('thead th:visible').filter({ has: page.locator('[data-column-label]', { hasText: exact }) }).first()
  await th.hover()
  await th.getByRole('button', { name: `${column} column menu` }).click()
}

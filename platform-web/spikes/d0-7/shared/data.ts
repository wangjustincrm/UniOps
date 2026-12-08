// Shared spike data. No imports, so every app can include it by relative path.
export interface ParentOption { value: string; label: string }
export const PARENTS: ParentOption[] = [
  { value: 'beverages', label: 'Beverages' },
  { value: 'dairy', label: 'Dairy' },
  { value: 'bakery', label: 'Bakery' },
  { value: 'produce', label: 'Produce' },
  { value: 'frozen', label: 'Frozen' },
  { value: 'snacks', label: 'Snacks' },
  { value: 'pantry', label: 'Pantry' },
  { value: 'household', label: 'Household' },
];

export interface ItemRow { id: string; code: string; name: string; status: string }
export const ROWS: ItemRow[] = Array.from({ length: 10 }, (_, i) => ({
  id: `r${i + 1}`,
  code: `C-${String(i + 1).padStart(3, '0')}`,
  name: ['Milk', 'Bread', 'Apples', 'Juice', 'Cheese', 'Rice', 'Soap', 'Chips', 'Peas', 'Tea'][i],
  status: i % 3 === 0 ? 'Draft' : 'Active',
}));

export interface CategoryValues { code: string; name: string; parent: string | null }

/** Reads ?dir=rtl once; used by every app before the first render. */
export function readDir(): 'ltr' | 'rtl' {
  const dir = new URLSearchParams(window.location.search).get('dir') === 'rtl' ? 'rtl' : 'ltr';
  document.documentElement.dir = dir;
  return dir;
}

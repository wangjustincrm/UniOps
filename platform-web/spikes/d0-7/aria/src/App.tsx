import { useState } from 'react';
import { CategoryForm } from './CategoryForm';
import { CategoryDialog } from './CategoryDialog';
import { ItemsTable } from './ItemsTable';
import type { CategoryValues } from '../../shared/data';

export function App() {
  const [status, setStatus] = useState('');
  const saved = (where: string) => (v: CategoryValues) => setStatus(`Saved ${v.code} (${where})`);
  return (
    <main>
      <h1>D0-7 spike: React Aria Components</h1>
      <section aria-labelledby="h-page" data-testid="page-form">
        <h2 id="h-page">New category (page)</h2>
        <CategoryForm onSaved={saved('page')} />
      </section>
      <p role="status" className="status" data-testid="status">{status}</p>
      <h2>Dialog placement</h2>
      <CategoryDialog onSaved={saved('dialog')} />
      <h2>Items</h2>
      <ItemsTable />
    </main>
  );
}

import { useState } from 'react';
import { Dialog } from 'radix-ui';
import { CategoryForm } from './CategoryForm';
import type { CategoryValues } from '../../shared/data';

export function CategoryDialog({ onSaved }: { onSaved: (v: CategoryValues) => void }) {
  const [open, setOpen] = useState(false);
  return (
    <Dialog.Root open={open} onOpenChange={setOpen}>
      <Dialog.Trigger className="button">New category (dialog)</Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Overlay className="backdrop" />
        <Dialog.Content className="dialog" aria-describedby={undefined}>
          <Dialog.Title className="dialog-title">New category</Dialog.Title>
          <CategoryForm onSaved={(v) => { setOpen(false); onSaved(v); }} onCancel={() => setOpen(false)} />
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

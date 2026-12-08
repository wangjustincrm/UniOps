import { useState } from 'react';
import { Dialog } from '@base-ui/react/dialog';
import { CategoryForm } from './CategoryForm';
import type { CategoryValues } from '../../shared/data';

export function CategoryDialog({ onSaved }: { onSaved: (v: CategoryValues) => void }) {
  const [open, setOpen] = useState(false);
  return (
    <Dialog.Root open={open} onOpenChange={setOpen}>
      <Dialog.Trigger className="button">New category (dialog)</Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Backdrop className="backdrop" />
        <Dialog.Popup className="dialog">
          <Dialog.Title className="dialog-title">New category</Dialog.Title>
          <CategoryForm onSaved={(v) => { setOpen(false); onSaved(v); }} onCancel={() => setOpen(false)} />
        </Dialog.Popup>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

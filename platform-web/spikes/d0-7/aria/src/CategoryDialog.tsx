import { useState } from 'react';
import { Button, Dialog, DialogTrigger, Heading, Modal, ModalOverlay } from 'react-aria-components';
import { CategoryForm } from './CategoryForm';
import type { CategoryValues } from '../../shared/data';

export function CategoryDialog({ onSaved }: { onSaved: (v: CategoryValues) => void }) {
  const [open, setOpen] = useState(false);
  return (
    <DialogTrigger isOpen={open} onOpenChange={setOpen}>
      <Button className="button">New category (dialog)</Button>
      <ModalOverlay className="backdrop" isDismissable>
        <Modal className="dialog">
          <Dialog>
            <Heading slot="title" className="dialog-title">New category</Heading>
            <CategoryForm onSaved={(v) => { setOpen(false); onSaved(v); }} onCancel={() => setOpen(false)} />
          </Dialog>
        </Modal>
      </ModalOverlay>
    </DialogTrigger>
  );
}

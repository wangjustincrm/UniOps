import type { FormEvent } from 'react';
import {
  Button, FieldError, Form, Input, Label, ListBox, ListBoxItem, Popover, Select, SelectValue, TextField,
} from 'react-aria-components';
import { PARENTS, type CategoryValues } from '../../shared/data';

export interface CategoryFormProps {
  onSaved: (values: CategoryValues) => void;
  /** When given, a Cancel button is shown (dialog placement). */
  onCancel?: () => void;
}

/** "New category": written once, used on the page and in the dialog. */
export function CategoryForm({ onSaved, onCancel }: CategoryFormProps) {
  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const d = new FormData(e.currentTarget);
    onSaved({ code: String(d.get('code')), name: String(d.get('name')), parent: (d.get('parent') as string) || null });
  };
  return (
    <Form className="form" aria-label="New category" onSubmit={submit}>
      <TextField name="code" isRequired className="field">
        <Label className="label">Code</Label>
        <Input className="input" autoComplete="off" />
        <FieldError className="error">Code is required</FieldError>
      </TextField>
      <TextField name="name" isRequired className="field">
        <Label className="label">Name</Label>
        <Input className="input" autoComplete="off" />
        <FieldError className="error">Name is required</FieldError>
      </TextField>
      <Select name="parent" placeholder="None" className="field">
        <Label className="label">Parent</Label>
        <Button className="trigger" data-testid="parent-trigger">
          <SelectValue />
          <span aria-hidden="true">▾</span>
        </Button>
        <Popover className="popup">
          <ListBox items={PARENTS}>
            {(p) => <ListBoxItem id={p.value} className="option">{p.label}</ListBoxItem>}
          </ListBox>
        </Popover>
      </Select>
      <div className="actions">
        <Button type="submit" className="button">Save</Button>
        {onCancel && <Button className="button secondary" onPress={onCancel}>Cancel</Button>}
      </div>
    </Form>
  );
}

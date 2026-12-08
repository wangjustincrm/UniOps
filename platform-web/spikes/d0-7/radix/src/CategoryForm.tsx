import { useId, type FormEvent } from 'react';
import { Form, Select } from 'radix-ui';
import { PARENTS, type CategoryValues } from '../../shared/data';

export interface CategoryFormProps {
  onSaved: (values: CategoryValues) => void;
  /** When given, a Cancel button is shown (dialog placement). */
  onCancel?: () => void;
}

/** "New category": written once, used on the page and in the dialog. */
export function CategoryForm({ onSaved, onCancel }: CategoryFormProps) {
  const parentId = useId();
  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const d = new FormData(e.currentTarget);
    onSaved({ code: String(d.get('code')), name: String(d.get('name')), parent: (d.get('parent') as string) || null });
  };
  return (
    <Form.Root className="form" aria-label="New category" onSubmit={submit}>
      <Form.Field name="code" className="field">
        <Form.Label className="label">Code</Form.Label>
        <Form.Control className="input" required autoComplete="off" />
        <Form.Message match="valueMissing" className="error">Code is required</Form.Message>
      </Form.Field>
      <Form.Field name="name" className="field">
        <Form.Label className="label">Name</Form.Label>
        <Form.Control className="input" required autoComplete="off" />
        <Form.Message match="valueMissing" className="error">Name is required</Form.Message>
      </Form.Field>
      <div className="field">
        <label className="label" htmlFor={parentId}>Parent</label>
        <Select.Root name="parent">
          <Select.Trigger id={parentId} className="trigger" data-testid="parent-trigger">
            <Select.Value placeholder="None" />
            <Select.Icon aria-hidden="true">▾</Select.Icon>
          </Select.Trigger>
          <Select.Portal>
            <Select.Content className="popup" position="popper" sideOffset={4}>
              <Select.Viewport>
                {PARENTS.map((p) => (
                  <Select.Item key={p.value} value={p.value} className="option">
                    <Select.ItemText>{p.label}</Select.ItemText>
                  </Select.Item>
                ))}
              </Select.Viewport>
            </Select.Content>
          </Select.Portal>
        </Select.Root>
      </div>
      <div className="actions">
        <Form.Submit className="button">Save</Form.Submit>
        {onCancel && <button type="button" className="button secondary" onClick={onCancel}>Cancel</button>}
      </div>
    </Form.Root>
  );
}

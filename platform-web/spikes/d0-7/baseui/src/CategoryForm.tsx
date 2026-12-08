import { Form } from '@base-ui/react/form';
import { Field } from '@base-ui/react/field';
import { Select } from '@base-ui/react/select';
import { PARENTS, type CategoryValues } from '../../shared/data';

const ITEMS = PARENTS.map((p) => ({ value: p.value, label: p.label }));

export interface CategoryFormProps {
  onSaved: (values: CategoryValues) => void;
  /** When given, a Cancel button is shown (dialog placement). */
  onCancel?: () => void;
}

/** "New category": written once, used on the page and in the dialog. */
export function CategoryForm({ onSaved, onCancel }: CategoryFormProps) {
  return (
    <Form
      className="form"
      aria-label="New category"
      onFormSubmit={(v) => onSaved({ code: v.code, name: v.name, parent: v.parent ?? null })}
    >
      <Field.Root name="code" className="field">
        <Field.Label className="label">Code</Field.Label>
        <Field.Control required className="input" autoComplete="off" />
        <Field.Error match="valueMissing" className="error">Code is required</Field.Error>
      </Field.Root>
      <Field.Root name="name" className="field">
        <Field.Label className="label">Name</Field.Label>
        <Field.Control required className="input" autoComplete="off" />
        <Field.Error match="valueMissing" className="error">Name is required</Field.Error>
      </Field.Root>
      <Field.Root name="parent" className="field">
        <Field.Label className="label" nativeLabel={false} render={<div />}>Parent</Field.Label>
        <Select.Root items={ITEMS} name="parent">
          <Select.Trigger className="trigger" data-testid="parent-trigger">
            <Select.Value placeholder="None" />
            <Select.Icon aria-hidden="true">▾</Select.Icon>
          </Select.Trigger>
          <Select.Portal>
            <Select.Positioner sideOffset={4} alignItemWithTrigger={false} className="positioner">
              <Select.Popup className="popup">
                <Select.List>
                  {ITEMS.map((p) => (
                    <Select.Item key={p.value} value={p.value} className="option">
                      <Select.ItemText>{p.label}</Select.ItemText>
                    </Select.Item>
                  ))}
                </Select.List>
              </Select.Popup>
            </Select.Positioner>
          </Select.Portal>
        </Select.Root>
      </Field.Root>
      <div className="actions">
        <button type="submit" className="button">Save</button>
        {onCancel && <button type="button" className="button secondary" onClick={onCancel}>Cancel</button>}
      </div>
    </Form>
  );
}

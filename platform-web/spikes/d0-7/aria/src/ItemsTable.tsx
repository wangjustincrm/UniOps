import { useState } from 'react';
import { Cell, Checkbox, Column, Row, Table, TableBody, TableHeader, type Selection } from 'react-aria-components';
import { ROWS } from '../../shared/data';

function Check({ label }: { label?: string }) {
  return (
    <Checkbox slot="selection" className="check-wrap" aria-label={label}>
      {({ isSelected, isIndeterminate }) => (
        <span className="check" aria-hidden="true">{isIndeterminate ? '–' : isSelected ? '✓' : ''}</span>
      )}
    </Checkbox>
  );
}

/** Keyboard grid with selection: React Aria Table (role=grid). */
export function ItemsTable() {
  const [selected, setSelected] = useState<Selection>(new Set());
  const count = selected === 'all' ? ROWS.length : selected.size;
  return (
    <>
      <div className="table-wrap">
        <Table
          aria-label="Items"
          className="table"
          selectionMode="multiple"
          selectionBehavior="toggle"
          selectedKeys={selected}
          onSelectionChange={setSelected}
        >
          <TableHeader>
            <Column><Check label="Select all rows" /></Column>
            <Column isRowHeader>Code</Column>
            <Column>Name</Column>
            <Column>Status</Column>
          </TableHeader>
          <TableBody items={ROWS}>
            {(r) => (
              <Row id={r.id} className="row">
                <Cell><Check /></Cell>
                <Cell>{r.code}</Cell><Cell>{r.name}</Cell><Cell>{r.status}</Cell>
              </Row>
            )}
          </TableBody>
        </Table>
      </div>
      <p className="count" aria-live="polite" data-testid="sel-count">{count} selected</p>
    </>
  );
}

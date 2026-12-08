import { useRef, useState, type KeyboardEvent } from 'react';
import { Checkbox } from '@base-ui/react/checkbox';
import { ROWS } from '../../shared/data';

/** Hand-written keyboard grid: Base UI has no table/grid primitive. */
export function ItemsTable() {
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [active, setActive] = useState(0);
  const rowRefs = useRef<(HTMLTableRowElement | null)[]>([]);
  const toggle = (id: string) =>
    setSelected((s) => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n; });
  const move = (i: number) => { const j = Math.max(0, Math.min(ROWS.length - 1, i)); setActive(j); rowRefs.current[j]?.focus(); };
  const onKey = (e: KeyboardEvent, i: number, id: string) => {
    if (e.key === 'ArrowDown') { e.preventDefault(); move(i + 1); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); move(i - 1); }
    else if (e.key === 'Home') { e.preventDefault(); move(0); }
    else if (e.key === 'End') { e.preventDefault(); move(ROWS.length - 1); }
    else if (e.key === ' ') { e.preventDefault(); toggle(id); }
  };
  const all = selected.size === ROWS.length;
  return (
    <>
      <div className="table-wrap">
        <table role="grid" aria-label="Items" aria-multiselectable="true" className="table">
          <thead>
            <tr>
              <th scope="col">
                <Checkbox.Root
                  className="check"
                  aria-label="Select all rows"
                  checked={all}
                  indeterminate={selected.size > 0 && !all}
                  onCheckedChange={() => setSelected(all ? new Set() : new Set(ROWS.map((r) => r.id)))}
                >
                  <Checkbox.Indicator aria-hidden="true">✓</Checkbox.Indicator>
                </Checkbox.Root>
              </th>
              <th scope="col">Code</th><th scope="col">Name</th><th scope="col">Status</th>
            </tr>
          </thead>
          <tbody>
            {ROWS.map((r, i) => (
              <tr
                key={r.id}
                ref={(el) => { rowRefs.current[i] = el; }}
                className="row"
                aria-selected={selected.has(r.id)}
                tabIndex={i === active ? 0 : -1}
                onFocus={() => setActive(i)}
                onClick={() => toggle(r.id)}
                onKeyDown={(e) => onKey(e, i, r.id)}
              >
                <td role="gridcell"><span className="check" aria-hidden="true">{selected.has(r.id) ? '✓' : ''}</span></td>
                <td role="gridcell">{r.code}</td><td role="gridcell">{r.name}</td><td role="gridcell">{r.status}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="count" aria-live="polite" data-testid="sel-count">{selected.size} selected</p>
    </>
  );
}

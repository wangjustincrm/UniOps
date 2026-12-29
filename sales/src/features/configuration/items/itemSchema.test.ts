import { describe, expect, it } from 'vitest'
import { unitsText } from './itemsApi'
import { BARCODE_MESSAGE, EA_MESSAGE, EXCEL_MESSAGE, UNITS_HINT, WEIGHT_REQUIRED, itemCreateSchema, itemEmptyValues, itemUpdateSchema, parseUnits } from './itemSchema'

const valid = { ...itemEmptyValues, item_code: 'CF0092', units: 'EA=1; CASE=6', upc: '062639300012', gtin: '10062639300019', gross_weight_lb_per_ea: 2.2 }
const issues = (r: { error?: { issues: { path: PropertyKey[]; message: string }[] } }) =>
  Object.fromEntries((r.error?.issues ?? []).map((i) => [i.path.join('.'), i.message]))

describe('item form', () => {
  it('units are written UNIT=factor and must include EA=1 (AC-OB-14)', () => {
    expect(parseUnits('EA=1; case=6; 2PACK=2')).toEqual({ units: [
      { unit: 'EA', factor: 1, titles: [] }, { unit: 'CASE', factor: 6, titles: [] }, { unit: '2PACK', factor: 2, titles: [] }] })
    expect(parseUnits('CASE=6').error).toBe(EA_MESSAGE)
    expect(parseUnits('EA=2').error).toBe(EA_MESSAGE)
    expect(parseUnits('EA=1; CASE=6; CASE=12').error).toBe('a unit appears twice')
    expect(parseUnits('EA=1; CASE').error).toMatch(/UNIT=factor/)
    expect(itemCreateSchema.safeParse(valid).success).toBe(true)
  })
  it('a unit may name its Shopify titles in brackets, each for one unit only', () => {
    expect(parseUnits('EA=1, CASE=6 [Case (6 Cans), Case of 6]; 2PACK=2 [2-Can]').units).toEqual([
      { unit: 'EA', factor: 1, titles: [] }, { unit: 'CASE', factor: 6, titles: ['Case (6 Cans)', 'Case of 6'] },
      { unit: '2PACK', factor: 2, titles: ['2-Can'] }])
    expect(unitsText([{ unit: 'EA', factor_ea: '1.0000', shopify_titles: [] },
      { unit: '2PACK', factor_ea: '2.0000', shopify_titles: ['2-Can', '2-Pack'] }])).toBe('EA=1; 2PACK=2 [2-Can, 2-Pack]')
    expect(parseUnits('EA=1; CASE=6 [2-Pack]; 2PACK=2').error).toMatch(/names both 2PACK and CASE/)
    expect(parseUnits('EA=1; CASE=6 [--]').error).toMatch(/no letters or digits/)
    expect(parseUnits('EA=1; CASE=6 [x').error).toBe(UNITS_HINT)
  })
  it('codes and barcodes refuse what Excel does to them', () => {
    expect(issues(itemCreateSchema.safeParse({ ...valid, item_code: '1.22E+11', upc: '62639300012', gtin: '1.00626E+13' }))).toEqual({
      item_code: EXCEL_MESSAGE, upc: BARCODE_MESSAGE, gtin: BARCODE_MESSAGE })
  })
  it('an active item held in the warehouse needs its gross weight; one not held, or inactive, does not', () => {
    const edit: Record<string, unknown> = { ...valid }
    delete edit.item_code
    for (const schema of [itemCreateSchema, itemUpdateSchema]) {
      const v = schema === itemCreateSchema ? valid : edit
      expect(issues(schema.safeParse({ ...v, gross_weight_lb_per_ea: null }))).toEqual({ gross_weight_lb_per_ea: WEIGHT_REQUIRED })
      expect(schema.safeParse({ ...v, gross_weight_lb_per_ea: 0.01 }).success).toBe(true)
      expect(schema.safeParse({ ...v, gross_weight_lb_per_ea: null, warehouse_held: false }).success).toBe(true)
      expect(schema.safeParse({ ...v, gross_weight_lb_per_ea: null, active: false }).success).toBe(true)
    }
  })
  it('a kind is one of the set ones (Product by default); a brand is free text up to 60', () => {
    expect(itemEmptyValues.kind).toBe('PRODUCT')
    expect(itemCreateSchema.safeParse({ ...valid, kind: 'MARKETING', brand: 'NIURISS' }).success).toBe(true)
    expect(itemCreateSchema.safeParse({ ...valid, kind: 'GIFT' }).success).toBe(false)
    expect(issues(itemCreateSchema.safeParse({ ...valid, brand: 'B'.repeat(61) }))).toHaveProperty('brand')
  })
})

// Resource definitions (FE §4.1, contract §12.5): what the generator writes from the OpenAPI document. Nothing in
// this file is written by hand per resource; a page states only its differences through defineList/defineForm.

export type FieldKind =
  | 'TEXT' | 'LONGTEXT' | 'EMAIL' | 'PHONE' | 'URL' | 'INT' | 'DECIMAL' | 'MONEY' | 'QTY' | 'PERCENT' | 'DATE'
  | 'INSTANT' | 'LOCAL_DATETIME' | 'TIME' | 'BOOL' | 'ENUM' | 'CODE' | 'REF' | 'TREE' | 'JSON' | 'FILE'
export type RouteClass = 'authenticated' | 'public' | 'signature'
export type FilterOp = '=' | '!=' | '<' | '<=' | '>' | '>=' | 'between' | 'in' | 'not_in' | 'empty' | 'child_of'

/** One `x-platform-fields` entry (contract §12.4), the members the stage-1 client reads. */
export interface FieldMeta {
  readonly name: string
  readonly kind: FieldKind
  readonly role: 'key' | 'version' | 'audit' | null
  readonly labelKey: string
  readonly required: boolean
  readonly nullable: boolean
  readonly maxLength: number | null
  /** DECIMAL, MONEY, QTY, PERCENT: the column's [digits, decimals] (contract §12.4); null when it has none. */
  readonly precision: readonly [number, number] | null
  readonly ref: string | null
  /** The values of an ENUM field with their message keys. */
  readonly enum: readonly { readonly value: string; readonly labelKey: string }[] | null
  readonly list: { readonly sort: boolean; readonly filter: boolean; readonly search: boolean; readonly visible: boolean } | null
  readonly ops: readonly FilterOp[]
  readonly form: { readonly on: readonly ('create' | 'update')[] } | null
  readonly writable: { readonly create: boolean; readonly update: boolean }
  readonly system: boolean
  /** PERSONAL and higher are masked in every answer: null, and named in the record's `_masked`. */
  readonly sensitivity: 'NORMAL' | 'PERSONAL' | 'CONFIDENTIAL' | 'SECRET'
  readonly maskable: boolean
  /** The permission that reads a masked value with `reveal`; null: never revealable. */
  readonly reveal: string | null
}

/** The limits of a write body member, from the request schema (JSON Schema words). */
export interface InputLimits {
  readonly required: boolean
  readonly maxLength?: number
  readonly pattern?: string
}

export interface BodySpec {
  readonly version: 'required' | 'optional' | 'none'
  readonly acks: 'list' | 'map' | 'none'
  readonly reason: 'required' | 'optional' | 'none'
}

export interface OperationRef {
  readonly operationId: string
  readonly kind: string
  readonly method: 'GET' | 'POST' | 'PATCH' | 'PUT' | 'DELETE'
  readonly path: string
  readonly permission: string | null
  readonly routeClass: RouteClass
  readonly allowedKey: string | null
  readonly body: BodySpec | null
  readonly background: boolean
  /** The operation takes an `Idempotency-Key` (contract §8.1): every write. */
  readonly idempotent: boolean
}

/** One thing a user does to one record besides editing it (`x-platform-action`, target `record`). */
export interface ActionDef {
  readonly id: string
  /** The generated proxy function's name. */
  readonly call: string
  readonly label: string
  readonly permission: string
  readonly reason: 'optional' | 'required'
}

/** The label of a reference, as the record carries it (contract §3.3). */
export interface RefLabel { readonly id: string; readonly label: string | null; readonly masked?: boolean }

export interface ListLimits {
  readonly pageSizes: readonly number[]
  readonly defaultPageSize: number
  readonly maxPageSize: number
  readonly maxOffset: number
}

/** A collection of lines of a document (`x-platform-record.parts`): written only inside the document's own form. */
export interface PartDef {
  readonly field: 'lines'
  readonly resource: string
  readonly label: string
  readonly labelPlural: string
  readonly titleField: string | null
  readonly fields: Readonly<Record<string, FieldMeta>>
  readonly inputs: { readonly create?: Readonly<Record<string, InputLimits>>; readonly update?: Readonly<Record<string, InputLimits>> }
}

export interface ResourceDef<TRecord = unknown> {
  readonly key: string
  readonly kind: string
  readonly keySpec: { readonly type: 'int' | 'uuid' | 'str' | 'composite'; readonly wire: 'number' | 'string' | 'object' }
  readonly label: string
  readonly labelPlural: string
  readonly titleField: string | null
  readonly permissions: { readonly read: string; readonly write: string | null; readonly delete: string | null }
  readonly fields: Readonly<Record<string, FieldMeta>>
  readonly inputs: { readonly create?: Readonly<Record<string, InputLimits>>; readonly update?: Readonly<Record<string, InputLimits>> }
  readonly parts: readonly PartDef[]
  readonly operations: Readonly<Partial<Record<string, OperationRef>>>
  readonly actions: readonly ActionDef[]
  readonly source: {
    readonly sort: readonly string[]
    readonly filter: readonly string[]
    readonly search: boolean
    readonly defaultSort: readonly { readonly field: string; readonly desc: boolean }[]
    readonly limits: ListLimits
  }
  /** Phantom member: ties the def to the record type for defineList/defineForm. */
  readonly __record?: TRecord
}

/** The record envelope members every record DTO carries (contract §3.4). */
export interface RecordEnvelope {
  readonly id: string | number
  readonly version?: number
  readonly _allowed?: Readonly<Record<string, boolean>>
  readonly _refusals?: Readonly<Record<string, string>>
  /** The fields whose value the server withheld (contract §3.4): their value is null, which is not "empty". */
  readonly _masked?: readonly string[]
}

export interface Paged<T> {
  readonly items: readonly T[]
  readonly totalCount: number | null
  readonly totalCapped?: boolean
  /** A keyset read: the cursor of the next page, or null on the last one. */
  readonly nextAfter?: string | null
}

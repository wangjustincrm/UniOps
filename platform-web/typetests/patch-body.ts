// Type tests of the generated client (owner review 2026-12-08, F-3). Compiled by `npm run typecheck`; every
// `@ts-expect-error` must be an error, so a generated PATCH body without `version` makes this file fail.
import { catalogCategoryApi } from '../app/gen/catalog.category.gen'
import type { CreateCategoryIn, UpdateCategoryIn } from '../app/gen/types.gen'

declare const id: string

// a PATCH body needs the version the form read
// @ts-expect-error version is required
void catalogCategoryApi.update(id, { name: 'x' })
// @ts-expect-error null is not a value of a NOT NULL member
void catalogCategoryApi.update(id, { version: 1, name: null })
// @ts-expect-error unknown members are not part of the wire body
void catalogCategoryApi.update(id, { version: 1, colour: 'red' })
// @ts-expect-error the key is the key text, not a number
void catalogCategoryApi.get(1)
// @ts-expect-error create needs both required members
void catalogCategoryApi.create({ code: 'A' })

// what is valid compiles
const update: UpdateCategoryIn = { version: 3, name: 'Renamed' }
const create: CreateCategoryIn = { code: 'A', name: 'B', _reason: 'imported' }
void catalogCategoryApi.update(id, update)
void catalogCategoryApi.create(create)

import { describe, expect, it } from 'vitest'
import {
  EXCEL_MESSAGE, HOST_KEY_MESSAGE, SECRET_NAME_MESSAGE, connectionCreateSchema, connectionEmptyValues, connectionFields, connectionUpdateSchema,
} from './connectionSchema'

const valid = { ...connectionEmptyValues, name: 'radiant', host: 'sftp-test', username: 'radiant', inbound_folder: '/in',
  secret_name: 'SALES_SECRET_SFTP_TEST' }
const issues = (r: { error?: { issues: { path: PropertyKey[]; message: string }[] } }) =>
  Object.fromEntries((r.error?.issues ?? []).map((i) => [i.path.join('.'), i.message]))

describe('connection form schema', () => {
  it('accepts a complete SFTP connection (the positive half)', () => {
    expect(connectionCreateSchema.safeParse(valid).success).toBe(true)
  })
  it('an SFTP connection needs host, user and secret name; a read folder to read, a write folder to write', () => {
    const r = connectionCreateSchema.safeParse({ ...valid, host: '', username: ' ', inbound_folder: null, secret_name: '' })
    expect(issues(r)).toEqual({ host: 'Required for an SFTP connection', username: 'Required for an SFTP connection',
      inbound_folder: 'Needed to read', secret_name: 'Required for an SFTP connection' })
    expect(issues(connectionCreateSchema.safeParse({ ...valid, can_read: false, inbound_folder: null }))).toEqual({})
    expect(issues(connectionCreateSchema.safeParse({ ...valid, can_write: true, outbound_folder: '' }))).toEqual({ outbound_folder: 'Needed to write' })
    expect(issues(connectionCreateSchema.safeParse({ ...valid, outbound_folder: '/in/', inbound_folder: '/in' }))).toEqual({ inbound_folder: 'Must not be the write folder' })
  })
  it('MOVE needs a processed folder; the secret is a variable name, never a password', () => {
    expect(issues(connectionUpdateSchema.safeParse({ ...valid, after_read: 'MOVE' }))).toEqual({ processed_folder: 'Needed when the file is moved after reading' })
    expect(issues(connectionCreateSchema.safeParse({ ...valid, secret_name: 'hunter2!' }))).toEqual({ secret_name: SECRET_NAME_MESSAGE })
  })
  it('host_key takes only a public key line; a token never; SHOPIFY none; Excel numbers refused', () => {
    expect(issues(connectionCreateSchema.safeParse({ ...valid, host_key: 'shpat_0123456789abcdef' }))).toEqual({ host_key: HOST_KEY_MESSAGE })
    expect(issues(connectionCreateSchema.safeParse({ ...valid, host_key: 'correct horse battery' }))).toEqual({ host_key: HOST_KEY_MESSAGE })
    expect(connectionCreateSchema.safeParse({ ...valid, host_key: 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOYyzHbjnpUgsd3f+LSfKEJkQUehyBzwkRpZ0hBihPDh' }).success).toBe(true)
    expect(issues(connectionCreateSchema.safeParse({ ...valid, kind: 'SHOPIFY', host_key: 'ssh-ed25519 AAAA' }))).toMatchObject({ host_key: 'A Shopify connection has no server key' })
    expect(issues(connectionCreateSchema.safeParse({ ...valid, username: '1.22E+11' }))).toEqual({ username: EXCEL_MESSAGE })
  })

  it('every schema field has an input and there is no password input', () => {
    const names = connectionFields.map((f) => f.name)
    for (const k of Object.keys(connectionCreateSchema.parse(valid))) expect(names).toContain(k)
    expect(names.some((n) => /password/i.test(n))).toBe(false)
  })
  it('a payment gateway (Authorize.Net, PayPal) needs its own host, its login and its secret name; it never writes', () => {
    const paypal = { ...connectionEmptyValues, name: 'paypal', kind: 'PAYPAL', host: 'api-m.paypal.com', username: 'client-id',
      secret_name: 'SALES_SECRET_PAYPAL', inbound_folder: null }
    expect(issues(connectionCreateSchema.safeParse(paypal))).toEqual({})
    expect(issues(connectionCreateSchema.safeParse({ ...paypal, host: 'api-m.sandbox.paypal.com' }))).toEqual({})
    expect(issues(connectionCreateSchema.safeParse({ ...paypal, host: 'api.authorize.net', username: '', can_write: true }))).toEqual({
      host: 'api-m.paypal.com (or api-m.sandbox.paypal.com for the sandbox)', username: 'Required for a PayPal connection',
      can_write: 'A PayPal connection only reads' })
    const anet = { ...paypal, kind: 'AUTHORIZE_NET', host: 'api.authorize.net', secret_name: 'SALES_SECRET_AUTHNET' }
    expect(issues(connectionCreateSchema.safeParse(anet))).toEqual({})
    expect(issues(connectionCreateSchema.safeParse({ ...anet, host: 'api-m.paypal.com' }))).toEqual({
      host: 'api.authorize.net (or apitest.authorize.net for the sandbox)' })
    const kind = connectionFields.find((f) => f.name === 'kind')!
    expect(kind.options?.map((o) => o.label)).toEqual(['SFTP', 'Shopify', 'Authorize.Net', 'PayPal', 'Amazon orders', 'Amazon settlements'])
  })
  it('Amazon orders is a store (its partner, like Shopify) at a fixed address with no login field; it never writes', () => {
    const amazon = { ...connectionEmptyValues, name: 'Amazon CA', kind: 'AMAZON', host: 'sellingpartnerapi-na.amazon.com',
      username: '', secret_name: 'SALES_SECRET_AMAZON', partner_code: 'AmazonCA', inbound_folder: null }
    expect(issues(connectionCreateSchema.safeParse(amazon))).toEqual({})
    expect(issues(connectionCreateSchema.safeParse({ ...amazon, partner_code: '', host: 'example.myshopify.com', can_write: true }))).toEqual({
      partner_code: 'Required for an Amazon connection', host: 'sellingpartnerapi-na.amazon.com', can_write: 'An Amazon connection only reads' })
    const settlements = { ...amazon, kind: 'AMAZON_SETTLEMENT', partner_code: '' }
    expect(issues(connectionCreateSchema.safeParse(settlements))).toEqual({})
    expect(issues(connectionCreateSchema.safeParse({ ...settlements, partner_code: 'AmazonCA' }))).toMatchObject({ partner_code: expect.stringMatching(/^Only for a store/) })
    const shown = (kind: string) => connectionFields.filter((f) => !f.showWhen || f.showWhen({ ...amazon, kind })).map((f) => f.name)
    expect(shown('AMAZON')).toEqual(expect.arrayContaining(['partner_code']))
    expect(shown('AMAZON')).not.toEqual(expect.arrayContaining(['username']))
    expect(shown('AMAZON')).not.toContain('can_write')
    expect(shown('SHOPIFY')).toEqual(expect.arrayContaining(['partner_code', 'can_write']))
  })
})

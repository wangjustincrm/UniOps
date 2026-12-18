// Refuses to check demo/web against a stale copy of the base's UI library.
// npm installs @uniops/base-ui as a COPY of base/web (not a link) and never refreshes it: after a change in
// base/web/src/platform-ui, tsc, eslint and vitest here would read the old copy (a false red, or worse a false green)
// until `bash demo/dev.sh sync` copies it again. `npm run typecheck|lint|test` and vitest itself (globalSetup) run this
// first; `npx tsc` alone does not, so use the npm scripts.
import { createHash } from 'node:crypto'
import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import { fileURLToPath } from 'node:url'

const WEB = fileURLToPath(new URL('..', import.meta.url))
const BASE = join(WEB, '../../base/web')
const COPY = join(WEB, 'node_modules/@uniops/base-ui')

function files(dir) {
  if (!existsSync(dir)) return new Map()
  const out = new Map()
  const walk = (d) => {
    for (const name of readdirSync(d)) {
      const p = join(d, name)
      if (statSync(p).isDirectory()) walk(p)
      else out.set(relative(dir, p), createHash('sha256').update(readFileSync(p)).digest('hex'))
    }
  }
  walk(dir)
  return out
}

export function staleness() {
  const differ = []
  const pairs = [[join(BASE, 'src/platform-ui'), join(COPY, 'src/platform-ui'), 'src/platform-ui/']]
  for (const [src, copy, label] of pairs) {
    const a = files(src), b = files(copy)
    if (a.size === 0) return [`${label} not found in base/web`]
    for (const [k, h] of a) if (b.get(k) !== h) differ.push(label + k + (b.has(k) ? ' (changed)' : ' (missing)'))
    for (const k of b.keys()) if (!a.has(k)) differ.push(label + k + ' (removed in base/web)')
  }
  const pkg = (d) => (existsSync(join(d, 'package.json')) ? readFileSync(join(d, 'package.json'), 'utf8') : '')
  if (pkg(BASE) !== pkg(COPY)) differ.push('package.json (changed)')
  return differ
}

export function refuseIfStale() {
  const differ = staleness()
  if (differ.length === 0) return
  const shown = differ.slice(0, 8).map((d) => `  ${d}`).join('\n')
  const more = differ.length > 8 ? `\n  ... and ${differ.length - 8} more` : ''
  throw new Error(
    `demo/web's copy of @uniops/base-ui differs from base/web (${differ.length} file(s)):\n${shown}${more}\n` +
      'The check would read the old copy. Run `bash demo/dev.sh sync` first (it also updates the running demo),\n' +
      'or, with no demo running, from demo/web: rsync -a --delete ../../base/web/src/platform-ui/ ' +
      'node_modules/@uniops/base-ui/src/platform-ui/ && cp ../../base/web/package.json ' +
      'node_modules/@uniops/base-ui/package.json',
  )
}

// vitest globalSetup
export default function setup() {
  refuseIfStale()
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  try {
    refuseIfStale()
  } catch (e) {
    console.error(e.message)
    process.exit(1)
  }
}

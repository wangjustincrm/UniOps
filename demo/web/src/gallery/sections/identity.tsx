import { useState } from 'react'
import { Button, Cluster, ExplainDialog, IdentityMovePage, ImpersonationBanner, OrgUnitsPage, PermissionProvider, RolesPage, SignInProviderPage, Stack, Text, UnheldNotice, UserSignInTab, UsersPage, ViewsProvider, type IdentityClient, type IdentityMoveClient, type MovePlan, type ProviderRead } from '@uniops/base-ui'
import type { GallerySection } from '../types'
import { Sample } from '../Sample'
import { galleryIdentity } from '../identityMemory'
import { memoryViews } from '../memoryClient'

// The base's identity screens over an in-memory back end (identityMemory.ts) with the service's own rules: "you" are a
// user administrator who holds the shop keys but not books.close.
const GRANTED = new Set(['identity.users.read', 'identity.users.roles', 'identity.users.permissions', 'identity.users.sign_in', 'identity.users.sessions', 'identity.roles.read', 'identity.roles.manage',
  'identity.org_units.read', 'identity.org_units.manage', 'identity.org_units.members', 'identity.data_rules.read',
  'identity.provider.read', 'identity.provider.rotate'])

export const identity: GallerySection = {
  id: 'identity',
  title: 'Users, roles and units',
  intro: "The base's identity screens, for any module: createIdentityClient over the module's own API client, then the "
    + 'two pages in its menu. Try your own roles (refused), the Auditor role (a key you do not hold) and the Clerk role; '
    + "open a role's Access (the matrix: Space gives a key, the change bar saves with a reason; the permission tree is under "
    + "Advanced: all keys) or a person's Permissions (keys from roles are locked). "
    + "Organization units: North gives Clerk to everyone below it (Dana, in Toronto); try East (your own unit, refused) "
    + 'or giving a unit the Auditor role (a key you do not hold).',
  shows: ['UsersPage', 'UserSignInTab', 'RolesPage', 'OrgUnitsPage', 'ImpersonationBanner', 'ExplainDialog', 'SignInProviderPage', 'UnheldNotice', 'IdentityMovePage'],
  Demo: () => (
    <PermissionProvider can={(k) => GRANTED.has(k)}>
      <ViewsProvider client={memoryViews}>
        <Stack gap={4}>
          <Sample name="UsersPage" use="Who may sign in; a person's roles and permissions on the record's tabs (not your own)">
            <UsersPage client={galleryIdentity} />
          </Sample>
          <Sample name="UserSignInTab" use={"A person's Sign-in tab (on their record in UsersPage): the accounts that sign them in, the history, their live sessions and "
            + 'who signed them out. Every change takes a reason. Unlink offers "Also sign out everywhere"; Sam holds a key you do not, so Sam\'s sign-in is refused'}>
            <SignInSample />
          </Sample>
          <Sample name="RolesPage" use="Roles: Properties, Access (the matrix with zone and Default, one Save with a reason); Retire, never delete">
            <RolesPage client={galleryIdentity} />
          </Sample>
          <Sample name="UnheldNotice" use={'Above Roles, for whoever manages roles: what a release added that nobody has been given yet (here "Reopen a '
            + 'closed period" and the Period reviewer role). Worked out from the code and the grants, never stored; nothing to say, nothing shown'}>
            <UnheldNotice client={galleryIdentity} />
          </Sample>
          <Sample name="ImpersonationBanner" use="While a Login-as session lasts: AppShell's banner, above every screen; it cannot be dismissed">
            <BannerSample />
          </Sample>
          <Sample name="OrgUnitsPage" use="Organization units: a tree; a unit's members hold its roles and the roles of every unit above it">
            <OrgUnitsPage client={galleryIdentity} />
          </Sample>
          <Sample name="SignInProviderPage" use={'The sign-in provider: its signing keys (the next one published a day before it signs; an old one kept '
            + 'until its tokens expire) and the modules that sign in. "Rotate now" takes a reason; a second one waits for the first to sign'}>
            <SignInProviderPage client={galleryProvider} />
          </Sample>
          <Sample name="IdentityMovePage" use={'Identity import: dry run (read only; it needs identity.users.manage and identity.roles.manage, '
            + 'granted here). Refusals first, in words; the counts; settings beside today\'s; the skipped who hold a moved role by '
            + 'name; the command to run at the server, never run from here'}>
            <PermissionProvider can={() => true}><IdentityMovePage client={galleryMove} /></PermissionProvider>
          </Sample>
          <Sample name="ExplainDialog" use="“Who can see this?” from a record's ⋯: per role or unit, its rows and the first part that is false">
            <ExplainSample />
          </Sample>
        </Stack>
      </ViewsProvider>
    </PermissionProvider>
  ),
}

// The provider's screen over memory (placeholders: made-up key ids and dates).
let rotations = 0
let providerState: ProviderRead = {
  issuer: 'https://uniops.example/idp', rotating: true, rotate_days: 90, publish_ahead_seconds: 86400, keep_seconds: 172800,
  keys: [
    { kid: 'k2-gallery-current-key-id-placeholder-000000', state: 'current', created_at: '2026-10-01T09:00:00Z', signs_from: '2026-10-02T09:00:00Z', signs_until: null, published_until: null, kind: 'schedule' },
    { kid: 'k1-gallery-previous-key-id-placeholder-00000', state: 'dropped', created_at: '2026-07-01T09:00:00Z', signs_from: '2026-07-01T09:00:00Z', signs_until: '2026-10-02T09:00:00Z', published_until: '2026-10-04T09:00:00Z', kind: 'first' },
  ],
  clients: [{ client_id: 'uniops-demo', name: 'UniOps Base demo', redirect_uris: ['https://uniops.example/auth/callback'],
    post_logout_redirect_uris: ['https://uniops.example/signed-out'], backchannel_logout_uri: 'https://uniops.example/auth/backchannel-logout' }],
}
const galleryProvider = {
  ...galleryIdentity,
  provider: async () => providerState,
  rotateKey: async () => {
    rotations += 1  // fixed placeholder dates: the sample's next key, published "now", signs a day later
    providerState = { ...providerState, keys: [{ kid: `k3-gallery-next-key-${rotations}`, state: 'next', created_at: '2026-12-18T09:00:00Z', signs_from: '2026-12-19T09:00:00Z', signs_until: null, published_until: null, kind: 'administrator' }, ...providerState.keys] }
    return providerState
  },
} as IdentityClient

// A dry run as the server would report it (placeholders: masked addresses, made-up people).
const galleryPlan = (part: 'people' | 'grants'): MovePlan => ({
  command: `python -m uniops_base.identity.move_from_uniops demo ${part} --apply --reason "<why>"`,
  applied: false,
  settings: { issuer: 'https://uniops.example/idp',
    email_code: { server: true, mailer: false, company_today: true, mode_now: 'everyone', mode_after: 'everyone' },
    password_expiry_days: { server: 90, company_today: 90 } },
  create: part === 'people'
    ? [{ user_id: 'u-1', name: 'Dana Clarke', email: 'd…@x', login: 'dana.clarke@example.com' }]
    : [{ role: 'clerk', key: 'shop.orders.read' }, { role: 'clerk', key: null, user_id: 'u-1', name: 'Dana Clarke', email: 'd…@x' }],
  update: part === 'people' ? [{ user_id: 'u-2', name: 'Sam Rivera', email: 's…@x', login: 'sam@example.com', changes: { display_name: ['Sam', 'Sam Rivera'] } }] : [],
  skip: part === 'people' ? [
    { user_id: 'u-3', name: 'Kim Lee', email: null, login: null, reason: 'no e-mail address', holds_moved_role: true },
    { user_id: 'u-4', name: 'Pat Moss', email: null, login: null, reason: 'no e-mail address', holds_moved_role: false },
  ] : [{ role: 'clerk', key: null, user_id: 'u-3', name: 'Kim Lee', email: null, reason: 'the person is not moved: no e-mail address' }],
  kept: part === 'people' ? [{ user_id: 'u-5', name: 'Lou Grant', email: 'l…@x', reason: 'password kept: changed in the base' }]
    : [{ role: 'admin', key: 'identity.users.manage', reason: 'the base gives it and the source does not' }],
  conflicts: part === 'people' ? [{ user_id: 'u-6', name: 'Jo Park', email: 'j…@x', code: 'deactivated_here', message: 'deactivated here; the source has them active' }] : [],
  refusals: part === 'people' ? [{ user_id: 'u-7', name: 'Ray Twin', email: 'r…@x', code: 'shared_email', message: 'r…@x is also Ria Twin\'s address' }] : [],
  notices: part === 'people' ? ['3 people are inactive: they are moved inactive'] : [],
  unchanged: part === 'people' ? 14 : 6,
  counts: {},
})
const galleryMove: IdentityMoveClient = { plan: async (part) => galleryPlan(part) }

// A session as /me reports it (placeholders); Back ends it here, and "Start again" brings it back for the sample.
const SESSION = { user_id: 'u-you', name: 'You (gallery)', session_id: 'gallery', expires_at: '2026-12-15T15:30:00Z' }
function BannerSample() {
  const [on, setOn] = useState(true)
  return on
    ? <ImpersonationBanner me={{ name: 'Dana Clarke', impersonator: SESSION }} onEnd={() => setOn(false)} />
    : <Cluster gap={2}><Text size="sm">Back to your own account: the banner is gone.</Text>
      <button type="button" className="text-sm font-medium text-primary-600 hover:underline" onClick={() => setOn(true)}>Start again</button></Cluster>
}

// The tab as it sits on a record, for Dana or Sam (both in identityMemory.ts / signInMemory.ts).
const PEOPLE = [{ id: 2, user_id: 'u-dana', display_name: 'Dana Clarke' }, { id: 3, user_id: 'u-sam', display_name: 'Sam Patel' }]
function SignInSample() {
  const [who, setWho] = useState(PEOPLE[0])
  return (
    <Stack gap={3}>
      <Cluster gap={2}>
        {PEOPLE.map((p) => (
          <Button key={p.id} size="sm" variant={p.id === who.id ? 'primary' : 'secondary'} onClick={() => setWho(p)}>{p.display_name}</Button>
        ))}
      </Cluster>
      <UserSignInTab key={who.id} client={galleryIdentity} user={who} />
    </Stack>
  )
}

function ExplainSample() {
  const [open, setOpen] = useState(false)
  return <>
    <Button variant="secondary" onClick={() => setOpen(true)}>Who can see invoice #7?</Button>
    {open && <ExplainDialog client={galleryIdentity} recordType="books.invoice" recordId={7} recordName="invoice #7" onOpenChange={setOpen} />}
  </>
}

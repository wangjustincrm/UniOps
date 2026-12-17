import { useState } from 'react'
import { Button, Cluster, ExplainDialog, ImpersonationBanner, OrgUnitsPage, PermissionProvider, RolesPage, Stack, Text, UserSignInTab, UsersPage, ViewsProvider } from '@uniops/base-ui'
import type { GallerySection } from '../types'
import { Sample } from '../Sample'
import { galleryIdentity } from '../identityMemory'
import { memoryViews } from '../memoryClient'

// The base's identity screens over an in-memory back end (identityMemory.ts) with the service's own rules: "you" are a
// user administrator who holds the shop keys but not books.close.
const GRANTED = new Set(['identity.users.read', 'identity.users.roles', 'identity.users.permissions', 'identity.users.sign_in', 'identity.users.sessions', 'identity.roles.read', 'identity.roles.manage',
  'identity.org_units.read', 'identity.org_units.manage', 'identity.org_units.members', 'identity.data_rules.read'])

export const identity: GallerySection = {
  id: 'identity',
  title: 'Users, roles and units',
  intro: "The base's identity screens, for any module: createIdentityClient over the module's own API client, then the "
    + 'two pages in its menu. Try your own roles (refused), the Auditor role (a key you do not hold) and the Clerk role; '
    + "open a role's Access (the matrix: Space gives a key, the change bar saves with a reason; the permission tree is under "
    + "Advanced: all keys) or a person's Permissions (keys from roles are locked). "
    + "Organization units: North gives Clerk to everyone below it (Dana, in Toronto); try East (your own unit, refused) "
    + 'or giving a unit the Auditor role (a key you do not hold).',
  shows: ['UsersPage', 'UserSignInTab', 'RolesPage', 'OrgUnitsPage', 'ImpersonationBanner', 'ExplainDialog'],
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
          <Sample name="ImpersonationBanner" use="While a Login-as session lasts: AppShell's banner, above every screen; it cannot be dismissed">
            <BannerSample />
          </Sample>
          <Sample name="OrgUnitsPage" use="Organization units: a tree; a unit's members hold its roles and the roles of every unit above it">
            <OrgUnitsPage client={galleryIdentity} />
          </Sample>
          <Sample name="ExplainDialog" use="“Who can see this?” from a record's ⋯: per role or unit, its rows and the first part that is false">
            <ExplainSample />
          </Sample>
        </Stack>
      </ViewsProvider>
    </PermissionProvider>
  ),
}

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

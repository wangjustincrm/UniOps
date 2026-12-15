import { OrgUnitsPage, PermissionProvider, RolesPage, Stack, UsersPage, ViewsProvider } from '@uniops/base-ui'
import type { GallerySection } from '../types'
import { Sample } from '../Sample'
import { galleryIdentity } from '../identityMemory'
import { memoryViews } from '../memoryClient'

// The base's identity screens over an in-memory back end (identityMemory.ts) with the service's own rules: "you" are a
// user administrator who holds the shop keys but not books.close.
const GRANTED = new Set(['identity.users.read', 'identity.users.roles', 'identity.users.permissions', 'identity.roles.read', 'identity.roles.manage',
  'identity.org_units.read', 'identity.org_units.manage', 'identity.org_units.members'])

export const identity: GallerySection = {
  id: 'identity',
  title: 'Users, roles and units',
  intro: "The base's identity screens, for any module: createIdentityClient over the module's own API client, then the "
    + 'two pages in its menu. Try your own roles (refused), the Auditor role (a key you do not hold) and the Clerk role; '
    + "open a role's Permissions (ABP's permission editor) or a person's Permissions (keys from roles are locked). "
    + "Organization units: North gives Clerk to everyone below it (Dana, in Toronto); try East (your own unit, refused) "
    + 'or giving a unit the Auditor role (a key you do not hold).',
  shows: ['UsersPage', 'RolesPage', 'OrgUnitsPage'],
  Demo: () => (
    <PermissionProvider can={(k) => GRANTED.has(k)}>
      <ViewsProvider client={memoryViews}>
        <Stack gap={4}>
          <Sample name="UsersPage" use="Who may sign in; a person's roles and permissions on the record's tabs (not your own)">
            <UsersPage client={galleryIdentity} />
          </Sample>
          <Sample name="RolesPage" use="Roles: Properties (Default), Permissions in the permission editor; Retire, never delete">
            <RolesPage client={galleryIdentity} />
          </Sample>
          <Sample name="OrgUnitsPage" use="Organization units: a tree; a unit's members hold its roles and the roles of every unit above it">
            <OrgUnitsPage client={galleryIdentity} />
          </Sample>
        </Stack>
      </ViewsProvider>
    </PermissionProvider>
  ),
}

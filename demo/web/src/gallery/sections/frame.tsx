import { DetailList, NotFoundPage, Stack, Text } from '@uniops/base-ui'
import type { GallerySection } from '../types'
import { Sample } from '../Sample'

const DECLARATION = `const PAGES: ShellPage[] = [
  { path: '/home', label: 'Home', icon: 'Home', permission: 'contacts.read', element: <HomePage />, section: 'Demo' },
  { path: '/contacts', label: 'Contacts', icon: 'Users', permission: 'contacts.read', element: <ContactsPage />, section: 'Records' },
  { path: '/gallery', label: 'Components', icon: 'LayoutGrid', element: <Gallery />, section: 'Base UI' },
]

<AppShell appName="Base Demo" appId="demo" pages={PAGES} access={access} user={user} headerSlot={picker} />`

export const frame: GallerySection = {
  id: 'frame',
  title: 'App frame',
  intro: 'The frame around every page of an application: the side menu, the tab bar, the header with the person, and the '
    + 'providers the pages expect. An application declares its pages once; the frame builds the menu (only what the '
    + 'person may open), the routes and the tabs from them.',
  shows: ['AppShell', 'AppTabBar', 'NavCards', 'NotFoundPage'],
  Demo: () => (
    <Stack gap={4}>
      <Sample name="AppShell" use="Once per application, around everything: you are looking at it now (menu on the left, header on top)">
        <Stack gap={3}>
          <DetailList items={[
            ['Menu', 'Built from the pages, filtered by permission, grouped by section; collapses to icons'],
            ['Tabs', 'Every page opens in a tab that keeps its state (a typed search stays when you come back)'],
            ['No access', "A page whose permission the person lacks: not in the menu, and \"no access\" if opened by its address"],
            ['Loading and errors', "Nothing shows until the person's permissions are read; a failed read is never shown as \"no access\""],
            ['Banner', "`banner`: a band above every screen, no-access ones too, e.g. identity's ImpersonationBanner while a Login-as lasts"],
          ]} />
          <Text size="sm" tone="muted">This demo's whole declaration:</Text>
          <pre className="overflow-x-auto rounded bg-neutral-900 p-3 font-mono text-xs text-neutral-100">{DECLARATION}</pre>
        </Stack>
      </Sample>
      <Sample name="NavCards" use="On a home page: the pages the person may open, as cards (the menu's own entries; one held elsewhere says why)">
        <Text size="sm">Open Home from the menu: its cards are this component, built from the same pages as the menu.</Text>
      </Sample>
      <Sample name="NotFoundPage" use="An address the app does not have, and a record that is missing or not yours to see: one answer for both">
        <NotFoundPage />
      </Sample>
      <Sample name="AppTabBar" use="Drawn by AppShell above the page: the open tabs, their menu (close others, reopen), the record-tab cap">
        <Text size="sm">Open Contacts and this page from the menu: both stay open as tabs above, and switching between them keeps each one as you left it.</Text>
      </Sample>
    </Stack>
  ),
}

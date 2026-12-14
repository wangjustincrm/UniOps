import { useState, type ReactNode } from 'react'
import {
  Badge, Button, HelpProvider, PageHelp, ShowMeAround, Stack, Text, TourManager, TourMark, TourScope, type HelpEntry, type HelpId,
} from '@uniops/base-ui'
import type { GallerySection } from '../types'
import { Sample } from '../Sample'

// The help texts a module would give (its own layer), and the places of its own tour stops in the slot table.
const TEXTS: Record<string, HelpEntry> = {
  'page:receiving': {
    title: 'Receiving',
    body: 'Goods that arrived at the dock: check each delivery against its purchase order, then post it to stock.',
    next: 'Open a delivery to count it.',
    tasks: ['Count a delivery against its purchase order', 'Post a counted delivery to stock', 'Report damaged goods'],
    about: { title: 'Where these come from', text: 'A delivery is made when the carrier books a dock door.' },
  },
  'receiving.door': { title: 'Dock door', body: 'Which door the truck is at. Pick one to see only its deliveries.' },
  'receiving.post': { title: 'Post to stock', body: 'Adds the counted quantities to stock. It cannot be undone; a correction is a new count.' },
  'receiving.status': { title: 'Status', body: 'Expected: not here yet. At the door: being unloaded. Counted: ready to post.' },
  'record.header': { title: 'The delivery', body: 'Its number and status. Copy the number beside it.' },
  'record.facts': { title: 'Key figures', body: 'What was ordered, what was counted, and the difference.' },
  'record.actions': { title: 'What to do next', body: 'The actions that fit this delivery now; the rest are in the more menu.' },
}
const LAYERS = [TEXTS]
// A module adds its page ids to HelpRegistry (module augmentation); the gallery names its one page id directly.
const PAGE_ID = 'page:receiving' as HelpId
const SLOTS = {
  'receiving.door': { order: 10, group: 'page' },
  'receiving.status': { order: 20, group: 'page' },
  'receiving.post': { order: 30, group: 'page' },
}

/** The providers the help parts need: the texts (HelpProvider) and the one tour manager (TourManager). */
function HelpRoot({ children }: { children: ReactNode }) {
  return (
    <HelpProvider layers={LAYERS}>
      <TourManager slots={SLOTS} appName="Gallery">{children}</TourManager>
    </HelpProvider>
  )
}

/** A small page whose parts are tour stops: what PageHelp's tour walks. */
function ReceivingPage() {
  return (
    <TourScope id="gallery:receiving">
      <Stack gap={3}>
        <div className="flex items-center gap-2">
          <h3 className="text-base font-semibold">Receiving</h3>
          <PageHelp id={PAGE_ID} page="Receiving" />
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <TourMark help="receiving.door" slot="receiving.door">
            <select aria-label="Dock door" className="rounded border border-neutral-300 px-2 py-1 text-sm">
              <option>All doors</option><option>Door 1</option><option>Door 2</option>
            </select>
          </TourMark>
          <TourMark help="receiving.status" slot="receiving.status"><Badge variant="warning">At the door</Badge></TourMark>
          <TourMark help="receiving.post" slot="receiving.post"><Button type="button" size="sm">Post to stock</Button></TourMark>
        </div>
      </Stack>
    </TourScope>
  )
}

/** A record's header and facts, each a stop; ShowMeAround walks them inside the record's own scope. */
function DeliveryRecord({ id }: { id: string }) {
  return (
    <TourScope id={`gallery:delivery:${id}`} kind="record">
      <div className="rounded-md border border-neutral-200 p-3">
        <Stack gap={2}>
          <div className="flex items-center justify-between gap-2">
            <TourMark as="div" help="record.header" slot="record.header" className="flex items-center gap-2">
              <Text weight="semibold">Delivery {id}</Text><Badge variant="info">Counted</Badge>
            </TourMark>
            <div className="flex items-center gap-1">
              <TourMark help="record.actions" slot="record.actions"><Button type="button" size="sm">Post to stock</Button></TourMark>
              <ShowMeAround />
            </div>
          </div>
          <TourMark as="div" help="record.facts" slot="record.facts" className="flex gap-4 text-sm">
            <span>Ordered 120</span><span>Counted 118</span><span className="text-warning-700">Short 2</span>
          </TourMark>
        </Stack>
      </div>
    </TourScope>
  )
}

function Marks() {
  const [shown, setShown] = useState(true)
  return (
    <TourScope id="gallery:marks" kind="record">
      <Stack gap={2}>
        <div className="flex items-center gap-2">
          <TourMark help="receiving.door" slot="receiving.door"><Button type="button" size="sm" variant="secondary">Door 3</Button></TourMark>
          {shown && <TourMark help="receiving.post" slot="receiving.post"><Button type="button" size="sm">Post to stock</Button></TourMark>}
          <ShowMeAround />
        </div>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={shown} onChange={(e) => setShown(e.target.checked)} />
          Show "Post to stock" (a stop that is not on screen is left out of the tour)
        </label>
      </Stack>
    </TourScope>
  )
}

export const help: GallerySection = {
  id: 'help',
  title: 'Help and tours',
  intro: "A page's ? opens its help: what it is for, its tasks, a search over every text and a tour of its parts. "
    + 'Parts mark themselves as tour stops; a scope keeps a record\'s stops apart from its page\'s.',
  shows: ['PageHelp', 'ShowMeAround', 'TourMark', 'TourScope'],
  Demo: () => (
    <HelpRoot>
      <Stack gap={4}>
        <Sample name="PageHelp" use="The ? beside a page's title: its help panel, tasks, search, and Show me (the page's tour)">
          <ReceivingPage />
        </Sample>
        <Sample name="ShowMeAround" use="A record's own tour, in its header: walks the stops of the record's scope">
          <DeliveryRecord id="D-20419" />
        </Sample>
        <Sample name="TourMark" use="Makes any element a tour stop: its help id and its named slot (the order)">
          <Marks />
        </Sample>
        <Sample name="TourScope" use="A tour's boundary (a page, a record): each scope walks only its own stops">
          <div className="grid gap-3 md:grid-cols-2">
            <DeliveryRecord id="D-20420" />
            <DeliveryRecord id="D-20421" />
          </div>
        </Sample>
      </Stack>
    </HelpRoot>
  ),
}

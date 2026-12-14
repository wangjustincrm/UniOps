import type { ComponentType } from 'react'

/** One gallery section: a group of components shown live, with what they are for.
 *  `shows` names every base-ui export the section demonstrates (gallery.test.tsx keeps the gallery complete). */
export interface GallerySection {
  id: string
  title: string
  /** One or two sentences: what this group is for and when a page uses it. */
  intro: string
  shows: string[]
  Demo: ComponentType
}

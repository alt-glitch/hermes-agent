/**
 * What each page route shows. A feature registers its view here (one row); the shells ask
 * `PageHost` to draw the current page: an overlay page as a card over the whole shell, any other
 * page inside the workspace in place of the chat. Unregistered pages draw nothing yet.
 */

import type { ComponentType } from 'react'

import type { Page, Route } from './routes'
import { CommandCenterPage } from '../settings/classic/command-center'
import { SettingsPage } from '../settings/settings-page'

export interface PageProps {
  /** The route's query (`?tab=...`). */
  readonly query: Readonly<Record<string, string>>
}

const VIEWS: Partial<Record<Page, ComponentType<PageProps>>> = {
  settings: SettingsPage,
  'command-center': CommandCenterPage,
}

export type PageRoute = Extract<Route, { kind: 'page' }>

export const PageHost = ({ route }: { readonly route: PageRoute }) => {
  const View = VIEWS[route.page]
  return View === undefined ? null : <View query={route.query} />
}

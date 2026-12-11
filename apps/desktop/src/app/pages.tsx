/**
 * What each page route shows. A feature registers its view here (one row); the shells ask
 * `PageHost` to draw the current page: an overlay page as a card over the whole shell, any other
 * page inside the workspace in place of the chat. Unregistered pages draw nothing yet.
 */

import type { ComponentType } from 'react'

import type { Page, Route } from './routes'
import { AgentsPage } from '../agents/agents-page'
import { CronPage } from '../cron/cron-page'
import { ProfilesPage } from '../profiles/profiles-page'
import { SessionImportPage } from '../session-import/session-import-page'
import { CommandCenterPage } from '../settings/classic/command-center'
import { SettingsPage } from '../settings/settings-page'
import { StarmapPage } from '../starmap/starmap-page'
import { WebhooksPage } from '../webhooks/webhooks-page'

export interface PageProps {
  /** The route's query (`?tab=...`). */
  readonly query: Readonly<Record<string, string>>
}

const VIEWS: Partial<Record<Page, ComponentType<PageProps>>> = {
  settings: SettingsPage,
  'command-center': CommandCenterPage,
  agents: AgentsPage,
  cron: CronPage,
  profiles: ProfilesPage,
  starmap: StarmapPage,
  webhooks: WebhooksPage,
  'session-import': SessionImportPage,
}

export type PageRoute = Extract<Route, { kind: 'page' }>

export const PageHost = ({ route }: { readonly route: PageRoute }) => {
  const View = VIEWS[route.page]
  return View === undefined ? null : <View query={route.query} />
}

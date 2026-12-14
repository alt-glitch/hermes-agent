/**
 * What each page route shows. A feature registers its view here (one row); the shells ask
 * `PageHost` to draw the current page: an overlay page as a card over the whole shell, any other
 * page inside the workspace in place of the chat. Unregistered pages draw nothing yet.
 */

import type { ComponentType } from 'react'

import type { Page, Route } from './routes'
import { AgentsPage } from '../agents/agents-page'
import { ArtifactsPage } from '../artifacts/artifacts-page'
import { GroupPage } from '../bots/group-page'
import { ConnectionsPage } from '../capabilities/connections/connections-page'
import { MarketPage } from '../capabilities/market/market-page'
import { CronPage } from '../cron/cron-page'
import { InboxPage } from '../inbox/inbox-page'
import { KanbanPage } from '../kanban/kanban-page'
import { MessagingPage } from '../messaging/messaging-page'
import { MoveToCloudPage } from '../move-to-cloud/move-to-cloud-page'
import { ProfilesPage } from '../profiles/profiles-page'
import { SessionImportPage } from '../session-import/session-import-page'
import { CommandCenterPage, SettingsPage } from '../settings/settings-page'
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
  artifacts: ArtifactsPage,
  capabilities: MarketPage,
  connections: ConnectionsPage,
  cron: CronPage,
  inbox: InboxPage,
  groups: GroupPage,
  kanban: KanbanPage,
  messaging: MessagingPage,
  'move-to-cloud': MoveToCloudPage,
  profiles: ProfilesPage,
  starmap: StarmapPage,
  webhooks: WebhooksPage,
  'session-import': SessionImportPage,
}

export type PageRoute = Extract<Route, { kind: 'page' }>

/** Whether a page has a view of its own (a workspace page without one keeps the chat). */
export const hasPageView = (page: Page): boolean => VIEWS[page] !== undefined

export const PageHost = ({ route }: { readonly route: PageRoute }) => {
  const View = VIEWS[route.page]
  return View === undefined ? null : <View query={route.query} />
}

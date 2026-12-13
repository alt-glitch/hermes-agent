/**
 * `/move-to-cloud?agent=<name>`: the retired Move to Hermes Cloud page, which the portal's
 * `hermes://open/move-to-cloud` link still opens. As in main it forwards, replacing itself in
 * history, to Settings > Backup & Transfer, keeping the cloud agent it names so the transfer list
 * marks that agent.
 */

import { useLayoutEffect } from 'react'

import type { PageProps } from '../app/pages'
import { formatRoute, type Route } from '../app/routes'

/** The query key naming the cloud agent to mark in the transfer list. */
export const CLOUD_AGENT_PARAM = 'cloudAgent'

export const backupRouteFor = (query: Readonly<Record<string, string>>): Extract<Route, { kind: 'page' }> => {
  const agent = (query['agent'] ?? '').trim()
  return {
    kind: 'page',
    page: 'settings',
    query: agent ? { tab: 'backup', [CLOUD_AGENT_PARAM]: agent } : { tab: 'backup' },
  }
}

export const MoveToCloudPage = ({ query }: PageProps) => {
  useLayoutEffect(() => {
    // Replace, not push: Back from Settings must not land here and forward again.
    window.location.replace(`#${formatRoute(backupRouteFor(query))}`)
  }, [query])
  return null
}

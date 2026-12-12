import type { BotActivity } from '@hermes/wire'

import type { Owner, Route } from '../app/routes'

/** One watermark per profile and connection. Preserve it through a stale
 * reply or an archive that moves the newest visible chat backwards. */
export const activityTracker = (owner: Owner, home: string) => {
  let previous: BotActivity | undefined
  return (next: BotActivity, route: Route) => {
    const before = previous
    if (before && next.last_active_at < before.last_active_at) return false
    previous = next
    if (!before || !next.session || !next.preview || before.last_active_at === next.last_active_at)
      return false
    if (before.preview === next.preview) return false
    if (route.kind !== 'session' || (route.session !== next.session && route.session !== next.tip))
      return true
    const focused = route.owner ?? { connection: 'local', profile: home }
    return focused.connection !== owner.connection || focused.profile !== owner.profile
  }
}

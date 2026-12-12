/** A roster row always resolves the profile's permanent chat on that backend.
 * The preview is only for display. A slow open loses navigation to a later click.
 */
import type { BotChat } from '@hermes/wire'

import type { Services } from '../app/services'
import { createResource, type Resource } from '../core/latest'
import { createStore, type ReadStore } from '../core/store'
import { openChat } from '../menus/session-actions'

export interface BotChats {
  readonly opening: ReadStore<string | null>
  preview(profile: string): Resource<BotChat>
  open(profile: string): Promise<void>
}

export const createBotChats = (services: Services): BotChats => {
  const { backends, route, conversations, toasts, t } = services
  const opening = createStore<string | null>(null)
  const cards = new Map<string, Resource<BotChat>>()
  let intent = 0

  const preview = (profile: string): Resource<BotChat> => {
    let card = cards.get(profile)
    if (card === undefined) {
      card = createResource(async () => (await backends.client(profile)).call('bots.get'))
      cards.set(profile, card)
    }
    return card
  }

  const open = async (profile: string): Promise<void> => {
    const mine = ++intent
    const before = route.get()
    const current = () => intent === mine && route.get() === before
    opening.set(profile)
    try {
      const client = await backends.client(profile)
      if (!current()) return
      const result = await client.call('bots.open')
      if (!current()) return
      const session = result.session
      if (!session) throw new Error(t.t('plugins.hermesBots.bot.loadFailed'))
      preview(profile).push(profile, result)
      void services.sessions(profile).load(profile)
      const chat = await conversations.open(profile, session.id)
      await chat.ready
      if (current()) openChat(services, { profile, session: session.id })
    } catch (error) {
      if (current()) {
        toasts.show({
          kind: 'error',
          title: t.t('plugins.hermesBots.bot.loadFailed'),
          message: error instanceof Error ? error.message : String(error),
        })
      }
    } finally {
      if (intent === mine) opening.set(null)
    }
  }
  return { opening, preview, open }
}

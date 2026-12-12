/** A roster row always resolves the profile's permanent chat on that backend.
 * The preview is only for display. A slow open loses navigation to a later click.
 */
import type { BotChat, CreateProfile, Groups, RoomId } from '@hermes/wire'

import type { Services } from '../app/services'
import { createResource, type Resource } from '../core/latest'
import { createStore, type ReadStore } from '../core/store'
import { openChat, openChatTab } from '../menus/session-actions'

export interface BotChats {
  readonly groups: Resource<Groups>
  group(room?: RoomId): void
  readonly opening: ReadStore<string | null>
  preview(profile: string): Resource<BotChat>
  open(profile: string, target?: 'tab'): Promise<void>
  startCreation(): void
  edit(profile: string): void
  create(params: CreateProfile): Promise<void>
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

  const open = async (profile: string, target?: 'tab' | 'introduce'): Promise<void> => {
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
      if (!current()) return
      const showChat = target === 'tab' ? openChatTab : openChat
      showChat(services, { profile, session: session.id })
      if (target === 'introduce' && result.created) {
        const sent = await chat.send({ text: t.t('plugins.hermesBots.bot.kickoff'), attachments: [] })
        if ('refused' in sent) toasts.show({ kind: 'error', message: sent.refused })
      }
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
  const create = async (params: CreateProfile): Promise<void> => {
    const before = route.get()
    const client = await backends.client()
    const profile = await client.call('profiles.create', { ...params, soul: identity(params) })
    // Once published, an open failure belongs to the chat. Retrying creation would collide.
    await services.profiles.load(backends.home())
    if (route.get() === before) await open(profile.name, 'introduce')
  }
  const show = (query: Record<string, string>) => services.navigate({ kind: 'page', page: 'profiles', query })
  return {
    groups: createResource(async profile => (await backends.client(profile)).call('groups.list')),
    group: room => services.navigate({ kind: 'page', page: 'groups', query: room ? { room } : {} }),
    opening,
    preview,
    open,
    create,
    startCreation: () => show({ create: 'bot', clone: backends.home() }),
    edit: profile => show({ edit: profile }),
  }
}

/** A custom SOUL is authoritative. A clone without one needs its own identity. */
const identity = ({ name, display_name, description, soul }: CreateProfile): string => {
  if (soul?.trim()) return soul
  const label = display_name?.trim() || name
  const lines = ['# ' + label, '']
  if (display_name?.trim()) lines.push('**Role:** ' + label)
  if (description?.trim()) lines.push('**Mission:** ' + description.trim())
  lines.push(
    '',
    'You are ' + label + ', a persistent named agent (profile `' + name + '`) on this machine.',
    'You keep your own memory, skills, and conversation history across sessions.',
  )
  return lines.join('\n')
}

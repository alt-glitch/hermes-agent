/** The renamed destinations shared by the welcome guide and command search. */
import type { Translator } from '../i18n/load'
import type { Services } from './services'
import type { Page } from './routes'

const go =
  (page: Page, tab?: string) =>
  ({ navigate }: Services) =>
    navigate({ kind: 'page', page, query: tab ? { tab } : {} })

export const places = (t: Translator) => ({
  chats: {
    glyph: 'comment-discussion',
    name: t.t('simplifiedAgents.chats'),
    open: ({ chatsOpen, navigate, chat }: Services) => {
      chatsOpen.set(true)
      navigate(chat.get())
    },
  },
  agents: { glyph: 'robot', name: t.t('profiles.title'), open: go('profiles') },
  library: { glyph: 'files', name: t.t('simplifiedAgents.library'), open: go('artifacts') },
  routines: { glyph: 'clock', name: t.t('cron.title'), open: go('cron') },
  machines: { glyph: 'server', name: t.t('settings.nav.gateway'), open: go('settings', 'gateway') },
  connections: {
    glyph: 'symbol-misc',
    name: t.t('features.connections.page.title'),
    open: go('connections'),
  },
})

export const renames = [
  ['sessions', 'chats', ['session']],
  ['profiles', 'agents', ['profile']],
  ['artifacts', 'library', ['artifact']],
  ['cron', 'routines', ['cron jobs', 'cron job', 'crons', 'scheduled jobs', 'scheduled job']],
  ['gateways', 'machines', ['gateway']],
] as const

const normalize = (text: string) => text.toLowerCase().trim().replace(/\s+/g, ' ')

export const formerPlace = (t: Translator, query: string) => {
  const term = normalize(query)
  if (term.length < 3) return null
  const names = renames.map(([code, key, alternatives]) => {
    const previous = t.t(`features.discovery.classicNames.${code}`)
    return { key, previous, words: [code, ...alternatives, normalize(previous)] }
  })
  return (
    names.find(name => name.words.includes(term)) ??
    names.find(name => name.words.some(word => word.startsWith(term))) ??
    null
  )
}

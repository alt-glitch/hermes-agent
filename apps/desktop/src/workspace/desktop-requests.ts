/** Desktop operations are accepted only by the local primary window, in the chat that sent the
 * turn. A tab may have stopped being active while the tool was running. Recheck on every call. */
import type { DesktopEndpoint, JsonObject } from '@hermes/wire'
import type { Services } from '../app/services'
import { addressOf, type BrowserDeck } from '../browser/tabs'
import { guide } from './tour'
import { readLines, terminalAction } from './terminals'

const PAGE_LENGTH = 24_000
const integer = (args: JsonObject, key: string): number | undefined => {
  const value = args[key]
  return typeof value === 'number' && Number.isSafeInteger(value) ? value : undefined
}

const previewUrl = (args: JsonObject) => {
  const raw = args['url']
  const url = typeof raw === 'string' && /^(?:https?|file):\/\//i.test(raw) ? addressOf(raw) : null
  if (!url) throw new Error('Choose a web URL or a local file to preview.')
  return url
}

const open = (deck: BrowserDeck, args: JsonObject) => {
  const url = previewUrl(args)
  const { pages } = deck.state.get()
  const existing = pages.find(page => page.location.get().url === url)
  if (existing) return deck.select(existing)
  const label = typeof args['label'] === 'string' ? args['label'].trim() : ''
  const target = new URL(url)
  if (target.protocol !== 'file:') return deck.add(url, label)
  if (target.hostname) throw new Error('A preview file must be local.')
  const path = decodeURIComponent(target.pathname).replace(/^\/(?=[a-z]:\/)/i, '')
  if (!path || path.includes('\0')) throw new Error('Invalid preview path.')
  const html = /\.html?$/i.test(path)
  deck.add(url, label || path.split('/').at(-1), html ? null : path)
}

const read = async (deck: BrowserDeck, args: JsonObject): Promise<JsonObject> => {
  const { active, pages } = deck.state.get()
  const { url, title } = active.location.get()
  if (!url) throw new Error('There is no open preview.')
  const meta = {
    url,
    title: title || active.label,
    kind: active.file ? 'file' : 'url',
    ...(pages.length > 1
      ? {
          active_tab_id: active.id,
          tabs: pages.map(page => ({
            id: page.id,
            url: page.location.get().url,
            label: page.label || page.location.get().title,
            kind: page.file ? 'file' : 'url',
          })),
        }
      : {}),
  }
  if (active.file) return { ...meta, path: active.file, note: 'Read this file with read_file.' }
  const reader = active.reader.get()
  if (!reader)
    return {
      ...meta,
      note: active.popped.get()
        ? 'The page is in a separate window.'
        : 'The page is still loading. Retry shortly.',
    }
  const text = await reader()
  if (
    active !== deck.state.get().active ||
    url !== active.location.get().url ||
    reader !== active.reader.get()
  )
    throw new Error('The preview changed during the read. Retry on the current page.')
  const start = Math.max(0, Math.min(text.length, integer(args, 'start') ?? 0))
  const count = Math.max(1, Math.min(PAGE_LENGTH, integer(args, 'count') ?? PAGE_LENGTH))
  const end = Math.min(text.length, start + count)
  return { ...meta, start, end, total_chars: text.length, text: text.slice(start, end) }
}

const reveal = (services: Services, args: JsonObject) => {
  const { workspace, chatsOpen, conversations, chat } = services
  const pane = args['pane']
  const profile = workspace.tabs.active.get().profile
  const route = chat.get()
  switch (pane) {
    case 'chat':
      document.querySelector<HTMLElement>('[data-pane-active="true"] [data-composer-input]')?.focus()
      break
    case 'sessions':
      chatsOpen.set(true)
      break
    case 'review':
    case 'files': {
      const live = route.kind === 'session' && conversations.peek(profile, route.session)
      if (live) workspace.artifacts(live).selection.set(null)
      workspace.sidebar.set(pane)
      break
    }
    case 'terminal': {
      const { visible, current } = workspace.terminals.state.get()
      if (!visible || current?.profile !== profile) terminalAction(services, 'toggle')
      break
    }
    default:
      throw new Error('Unknown workspace pane.')
  }
}

export const desktopRequests = () => {
  let window: Services | undefined
  let guidance = 0
  const forProfile = (profile: string): DesktopEndpoint => ({
    methods: [
      'preview.open',
      'preview.close',
      'preview.read',
      'pane.reveal',
      'tour',
      'tip.show',
      'terminal.read',
      'terminal.close',
    ],
    async handle(session, method, args) {
      if (!window || window.bridge.boot.window.kind !== 'main' || window.backends.connection !== 'local')
        throw new Error('A local Desktop window is required.')
      const { workspace } = window
      const tab = workspace.tabs.active.get()
      const here = window.route.get()
      if (
        tab.profile !== profile ||
        tab.route.kind !== 'session' ||
        tab.route.session !== session ||
        here.kind !== 'session' ||
        here.session !== session ||
        (here.owner && here.owner.connection !== 'local')
      )
        throw new Error('Open this chat in Desktop before using its workspace.')
      switch (method) {
        case 'tour':
        case 'tip.show': {
          const requested = ++guidance
          return guide(window, method, args, () => guidance === requested)
        }
        case 'pane.reveal':
          reveal(window, args)
          break
        case 'preview.open': {
          const deck = workspace.browser.forChat(tab, true)
          if (!deck) throw new Error('No preview available for this chat.')
          open(deck, args)
          workspace.sidebar.set('browser')
          break
        }
        case 'preview.close': {
          const deck = workspace.browser.forChat(tab, false)
          if (!deck) break
          if (args['url']) {
            const url = previewUrl(args)
            const { pages } = deck.state.get()
            const page = pages.find(item => item.location.get().url === url)
            if (!page) break
            deck.remove(page)
            if (pages.length > 1) break
          }
          if (workspace.sidebar.get() === 'browser') workspace.sidebar.set(null)
          break
        }
        case 'preview.read': {
          const deck = workspace.browser.forChat(tab, false)
          if (!deck || workspace.sidebar.get() !== 'browser') throw new Error('There is no visible preview.')
          const result = await read(deck, args)
          if (tab !== workspace.tabs.active.get() || workspace.sidebar.get() !== 'browser')
            throw new Error('The preview changed during the read. Retry on the current page.')
          return result
        }
        case 'terminal.read': {
          const { visible, current } = workspace.terminals.state.get()
          if (visible && current?.profile === profile) {
            const start = integer(args, 'start')
            const count = integer(args, 'count')
            if (current.read) return current.read(start, count)
            if (current.process?.live.id === session) {
              const { live, job } = current.process
              const output = live.activity.get().processes.find(process => process.id === job.id) ?? job
              const lines = output.output.tail.split('\n')
              return readLines(
                lines.length,
                lines.length,
                0,
                lines.length - 1,
                i => lines[i] ?? '',
                start,
                count,
              )
            }
          }
          throw new Error('There is no active terminal for this chat.')
        }
        case 'terminal.close': {
          // close_terminal only dismisses a read-only agent process. It never
          // stops the process and it cannot close an interactive shell.
          const job = workspace.terminals.state
            .get()
            .tabs.find(
              item =>
                item.profile === profile &&
                item.process?.live.id === session &&
                item.process.job.id === args['process_id'],
            )
          if (job) workspace.terminals.close(job)
          break
        }
      }
      return { success: true }
    },
  })
  return {
    forProfile,
    attach: (services: Services) => {
      window = services
    },
  }
}

/** Guest URLs, including possible auth parameters, never enter app routes or
 * saved layouts. Each editor keeps its pages across tab switches and first send. */
import { isProfileId, type Bridge, type ProfileId } from '@hermes/desktop-ipc'
import type { ComposerBuffer } from '../composer/buffer'
import { createStore } from '../core/store'
import type { ChatTab } from '../panes/tabs'
import type { GuestDocument } from './guidance'

export const addressOf = (input: string): string | null => {
  const text = input.trim()
  if (
    !text ||
    /[\t\n\r]/.test(text) ||
    /^(javascript|data|blob|about|chrome|devtools|view-source):/i.test(text)
  )
    return null
  const local = /^(?:localhost|127\.\d+\.\d+\.\d+|0\.0\.0\.0|\[::1\])(?::\d+)?(?:[/?#]|$)/i.test(text)
  const hostPort = /^(?:\[[a-f\d:]+\]|[a-z\d.-]+):\d+(?:[/?#]|$)/i.test(text)
  if (!hostPort && /^[a-z][a-z\d+.-]*:/i.test(text) && !/^(?:https?|file):\/\//i.test(text)) return null
  const candidate = /^(?:https?|file):\/\//i.test(text) ? text : (local ? 'http://' : 'https://') + text
  try {
    const url = new URL(candidate)
    if (url.username || url.password || !['https:', 'http:', 'file:'].includes(url.protocol)) return null
    return url.href
  } catch {
    return null
  }
}

export const createPage = (
  profile: ProfileId,
  url = '',
  id: string = crypto.randomUUID(),
  label = '',
  file: string | null = null,
) => ({
  label,
  file,
  reload: createStore<(() => void) | null>(null),
  reader: createStore<(() => Promise<string>) | null>(null),
  document: createStore<GuestDocument | null>(null),
  id,
  profile,
  location: createStore({ url, title: '' }),
  popped: createStore(false),
})
export type BrowserPage = ReturnType<typeof createPage>
const createDeck = (profile: ProfileId) => {
  const first = createPage(profile)
  const state = createStore<{ pages: readonly BrowserPage[]; active: BrowserPage }>({
    pages: [first],
    active: first,
  })
  const select = (active: BrowserPage) => state.update(old => ({ ...old, active }))
  const add = (url = '', label = '', file: string | null = null) => {
    const active = createPage(profile, url, undefined, label, file)
    state.update(({ pages }) => ({
      pages: url && pages.length === 1 && !pages[0]?.location.get().url ? [active] : [...pages, active],
      active,
    }))
  }
  const remove = (target: BrowserPage) => {
    const current = state.get()
    const pages = current.pages.filter(page => page !== target)
    const active =
      current.active === target ? (pages[current.pages.indexOf(target)] ?? pages.at(-1)) : current.active
    if (active) state.set({ pages, active })
    else {
      const empty = createPage(profile)
      state.set({ pages: [empty], active: empty })
    }
  }
  return { state, select, add, remove }
}
export type BrowserDeck = ReturnType<typeof createDeck>

export const createBrowserTabs = () => {
  const decks = new WeakMap<ComposerBuffer, BrowserDeck>()
  const forChat = (tab: ChatTab, open: boolean) => {
    const existing = decks.get(tab.buffer)
    if (existing || !open || !isProfileId(tab.profile)) return existing
    const deck = createDeck(tab.profile)
    decks.set(tab.buffer, deck)
    return deck
  }
  const preview = (tab: ChatTab, href: string) => {
    const url = addressOf(href)
    if (!url || !/^https?:\/\//i.test(href)) return false
    const deck = forChat(tab, true)
    if (!deck) return false
    const active = deck.state.get().active
    if (!active.location.get().url) active.location.set({ url, title: '' })
    else deck.add(url)
    return true
  }
  const closeActive = (tab: ChatTab, hide: () => void) => {
    const deck = forChat(tab, false)
    if (!deck) return hide()
    const { pages, active } = deck.state.get()
    if (pages.length === 1) hide()
    deck.remove(active)
  }
  return { forChat, preview, closeActive }
}

// A fresh, unguessable tab id is all the native window needs. Transfer the
// current address and profile directly between the two renderer windows.
type Notice = string | { url: string; profile: ProfileId }
export const popoutChannel = (id: string, receive: (message: unknown) => void) => {
  const channel = new BroadcastChannel('hermes.browser.' + id)
  channel.addEventListener('message', (event: MessageEvent<unknown>) => receive(event.data))
  return {
    // oxlint-disable-next-line unicorn/require-post-message-target-origin -- BroadcastChannel is scoped to the origin by Chromium.
    send: (message: Notice) => channel.postMessage(message),
    close: () => channel.close(),
  }
}

/** Keep the handoff alive while a settings overlay hides the chat. Start
 * listening before asking Electron to create the other window. */
export const popOut = async (bridge: Bridge, page: BrowserPage) => {
  if (page.popped.get()) return bridge.invoke('window.openBrowser', { tabId: page.id })
  const channel = popoutChannel(page.id, message => {
    if (message === 'ready') channel.send({ url: page.location.get().url, profile: page.profile })
    else if (typeof message === 'string') {
      const url = addressOf(message)
      if (url) page.location.set({ url, title: '' })
    }
  })
  const off = bridge.on('window.browserClosed', id => {
    if (id === page.id) dock()
  })
  const dock = () => {
    off()
    channel.close()
    page.popped.set(false)
  }
  page.popped.set(true)
  try {
    await bridge.invoke('window.openBrowser', { tabId: page.id })
  } catch (error) {
    dock()
    throw error
  }
}

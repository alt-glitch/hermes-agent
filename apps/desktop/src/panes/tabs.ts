/**
 * One strip per chat pane, with one selection each. The focused pane owns the
 * address bar, keyboard actions and workspace. Switching panes never changes
 * who owns an editor, an upload, or a send already in flight.
 */
import { isProfileId, s } from '@hermes/desktop-ipc'
import { isId, type MessageId, type SessionId } from '@hermes/wire'
import type { Route } from '../app/routes'
import type { WindowBasics } from '../app/services'
import { createBuffer, type ComposerBuffer } from '../composer/buffer'
import type { PageRequest } from '../conversation/thread-paging'
import { createDrafts } from '../composer/drafts'
import { carryUnsent, type RestoredDraftNotice } from '../composer/gone'
import { isEmptyDraft } from '../composer/draft'
import { owner, ownerKey, refKey, sameOwner, type Owner } from '../core/ids'
import { createStore, derive, type Store } from '../core/store'
import { createFileTabs } from '../workspace/file-tabs'
import { createChatPanels } from './chat-panels'
import { profileChange } from './profile-change'
import { leaves, removeAt, splitAt, type Axis, type DropSide, type Edge, type Split } from './split'

type SessionRoute = Extract<Route, { kind: 'session' }>
type ChatRoute = Extract<Route, { kind: 'new-chat' | 'session' }>
// A native picker path can only be used locally. A project on a gateway
// belongs to the owner whose projects.list supplied the choice.
type Folder = string | { readonly owner: Owner; readonly path: string }

export interface ChatTab {
  readonly key: string
  readonly draftId: string
  readonly route: ChatRoute
  readonly profile: string
  readonly buffer: ComposerBuffer
  /** A search selection for this visit only. Never replay it on restart. */
  readonly reveal: Store<MessageId | null>
  /** The last PageUp/PageDown pressed for this tab's thread while it had the focus. */
  readonly page: Store<PageRequest | null>
  /** Its composer's model picker is open (a failed turn's "Choose a model" opens it). */
  readonly models: Store<boolean>
  /** undefined follows the machine default, null means the user chose Home. */
  readonly folder: Store<string | null | undefined>
  /** A draft launched inside a named project, even when it has no primary folder. */
  readonly project: string | null
}

export interface Group {
  readonly tabs: readonly ChatTab[]
  readonly selected: ChatTab
  /** Closing a just-opened tab returns to the opener. Any other selection forgets it. */
  readonly opener: ChatTab | null
}

const group = (selected: ChatTab): Group => ({ tabs: [selected], selected, opener: null })
const remove = (from: Group, tab: ChatTab): Group | null => {
  const tabs = from.tabs.filter(item => item !== tab)
  const neighbor = tabs[from.tabs.indexOf(tab)] ?? tabs.at(-1)
  if (!neighbor) return null
  if (from.selected !== tab) return { ...from, tabs, opener: from.opener === tab ? null : from.opener }
  return { tabs, selected: from.opener ?? neighbor, opener: null }
}

const savedTab = s.object({
  profile: s.brand(s.string(), isProfileId, 'profile'),
  chat: s.union(
    s.object({
      session: s.brand(s.string(), (id): id is SessionId => isId('SessionId', id), 'session'),
    }),
    s.object({
      draft: s.string({ pattern: /^[0-9a-f-]{36}$/ }),
      folder: s.optional(s.nullable(s.string({ min: 1 }))),
      gatewayFolder: s.optional(s.nullable(s.string({ min: 1 }))),
      project: s.optional(s.string({ min: 1 })),
    }),
  ),
})

// Preserve the saved indices until each pane's selection has been resolved.
// One obsolete entry should leave a hole, never invalidate its neighbors.
const savedIndex = s.withDefault(s.number({ int: true, min: 0 }), 0)
const savedGroup = s.object({
  selected: savedIndex,
  tabs: s.array(s.withDefault(s.nullable(savedTab), null)),
})
const savedTabs = s.object({
  focus: savedIndex,
  groups: s.array(s.withDefault(s.nullable(savedGroup), null)),
})

interface Options {
  readonly home: string
  readonly connection: string
  readonly splits: Store<Split>
  readonly persist: boolean
  readonly initial?: string | null
  readonly profiles: ReadonlySet<string>
  readonly awaitingRoster?: boolean
  readonly running: (profile: string, session: SessionId) => boolean
}

export interface ChatDeck {
  readonly groups: readonly Group[]
  readonly active: Group
}

export const createChatTabs = (
  window: Pick<WindowBasics, 'kv' | 'navigate' | 'route'>,
  { home, connection, splits, persist, profiles, running, initial, awaitingRoster = false }: Options,
) => {
  const { kv, navigate, route } = window
  const drafts = createDrafts(kv)
  const storage = 'hermes.desktop.tabs.v1:' + ownerKey(owner(connection, home))
  const panels = createChatPanels(persist ? { kv, key: storage + ':panels' } : undefined)
  const files = createFileTabs(
    persist && connection === 'local' ? { kv, key: storage + ':files', profiles, awaitingRoster } : undefined,
  )
  const closed: { tab: ChatTab; index: number; pane: number }[] = []
  const confirming = createStore<readonly ChatTab[]>([])
  const reviewUnsaved = createStore(false)
  const unsaved = createStore<
    readonly {
      id: string
      profile: string
      buffer: ComposerBuffer
      shown: ReturnType<ComposerBuffer['state']['get']>
    }[]
  >([])
  const target = (profile: string, session: SessionId): SessionRoute => ({
    kind: 'session',
    session,
    owner: profile === home && connection === 'local' ? null : { connection, profile },
  })
  const make = (
    profile: string,
    current: ChatRoute,
    draft: string = crypto.randomUUID(),
    folder?: string | null,
    project: string | null = null,
  ): ChatTab => {
    const who = owner(connection, profile)
    const key =
      current.kind === 'session'
        ? refKey({ owner: who, sessionId: current.session })
        : 'fresh:' + ownerKey(who) + '/' + draft
    const buffer = createBuffer(drafts, key)
    buffer.unsaved.subscribe(() => {
      const rest = unsaved.get().filter(item => item.buffer !== buffer)
      if (buffer.unsaved.get()) rest.push({ id: key, profile, buffer, shown: buffer.state.get() })
      unsaved.set(rest)
    })
    return {
      key,
      draftId: draft,
      route: current,
      profile,
      buffer,
      reveal: createStore<MessageId | null>(null),
      page: createStore<PageRequest | null>(null),
      models: createStore(false),
      folder: createStore<string | null | undefined>(folder),
      project,
    }
  }
  const fresh = (profile = home) => make(profile, { kind: 'new-chat' })
  // The gateway can accept a socket before it can list its profiles. Keep
  // unverified rows in their saved slots, never opening a client for them.
  type Saved = s.Infer<typeof savedTab>
  const pending: { pane: number; index: number; selected: boolean; item: Saved }[] = []
  const placeholders = new Set<ChatTab>()
  const decode = ({ profile, chat }: Saved) =>
    'session' in chat
      ? make(profile, target(profile, chat.session))
      : make(
          profile,
          { kind: 'new-chat' },
          chat.draft,
          connection === 'local' ? chat.folder : chat.gatewayFolder,
          chat.project,
        )
  const restore = (): ChatDeck => {
    const saved = persist ? kv.get(storage) : null
    if (saved) {
      const decoded = s.parseJsonText(savedTabs, saved)
      if (decoded.ok) {
        const keys = new Set<string>()
        const groups = decoded.value.groups.map((entry, pane) => {
          if (!entry) return group(fresh())
          const tabs: ChatTab[] = []
          let selected: ChatTab | undefined
          for (const [index, item] of entry.tabs.entries()) {
            if (!item) continue
            if (!profiles.has(item.profile)) {
              if (awaitingRoster) pending.push({ pane, index, selected: index === entry.selected, item })
              continue
            }
            const tab = decode(item)
            if (keys.has(tab.key)) continue
            keys.add(tab.key)
            tabs.push(tab)
            if (index === entry.selected) selected = tab
          }
          selected ??= tabs[0]
          if (selected) return { tabs, selected, opener: null }
          const empty = fresh()
          if (awaitingRoster) placeholders.add(empty)
          return group(empty)
        })
        const active = groups[decoded.value.focus] ?? groups[0]
        if (active) return { groups, active }
      }
    }
    // An explicit Desktop default may seed a new window. Restoration above
    // always wins for an existing deck, especially unsent drafts.
    const fallback = group(fresh(persist && initial && profiles.has(initial) ? initial : home))
    return { groups: [fallback], active: fallback }
  }
  const state = createStore<ChatDeck>(restore())
  const active = derive(state, deck => deck.active.selected)
  const locate = (tab: ChatTab) => state.get().groups.find(strip => strip.tabs.includes(tab))
  const all = () => state.get().groups.flatMap(strip => strip.tabs)
  const find = (profile: string, session: SessionId) =>
    all().find(
      tab => tab.profile === profile && tab.route.kind === 'session' && tab.route.session === session,
    )
  const encode = (tab: ChatTab) => ({
    profile: tab.profile,
    chat:
      tab.route.kind === 'session'
        ? { session: tab.route.session }
        : {
            draft: tab.draftId,
            project: tab.project ?? undefined,
            ...(connection === 'local' ? { folder: tab.folder.get() } : { gatewayFolder: tab.folder.get() }),
          },
  })
  const save = (deck: ChatDeck = state.get()) => {
    if (!persist) return
    const groups = deck.groups.map(strip => {
      const tabs = strip.tabs.map<Saved | ReturnType<typeof encode>>(encode)
      return { tabs, selected: tabs[strip.tabs.indexOf(strip.selected)] }
    })
    for (const { pane, index, item } of pending) {
      const destination = groups[pane] ?? groups.at(-1)
      destination?.tabs.splice(index, 0, item)
    }
    kv.set(
      storage,
      JSON.stringify({
        focus: deck.groups.indexOf(deck.active),
        groups: groups.map(({ tabs, selected }) => ({
          tabs,
          selected: selected ? tabs.indexOf(selected) : 0,
        })),
      }),
    )
  }
  const front = () => {
    const next = active.get().route
    const here = route.get()
    if (here.kind === 'new-chat' && next.kind === 'new-chat') return
    if (
      here.kind === 'session' &&
      next.kind === 'session' &&
      here.session === next.session &&
      (here.owner?.profile ?? home) === active.get().profile
    )
      return
    navigate(next)
  }
  const replace = (from: Group, to: Group, focus = true) => {
    const deck = state.get()
    state.set({
      groups: deck.groups.map(item => (item === from ? to : item)),
      active: focus || from === deck.active ? to : deck.active,
    })
  }
  const select = (tab: ChatTab) => {
    const from = locate(tab)
    if (!from) return
    if (from.selected !== tab) replace(from, { ...from, selected: tab, opener: null })
    else if (state.get().active !== from) state.update(deck => ({ ...deck, active: from }))
    front()
  }
  const append = (from: Group, tab: ChatTab, position = from.tabs.length) => {
    const tabs = from.tabs.toSpliced(position, 0, tab)
    replace(from, { tabs, selected: tab, opener: from.selected })
    front()
  }
  const replaceCurrent = (tab: ChatTab) => {
    const from = state.get().active
    const previous = from.selected
    // A sidebar click may replace a chat but must never discard an unsent fresh draft.
    if (previous.buffer.unsaved.get() || (previous.route.kind === 'new-chat' && !blank(previous)))
      return append(from, tab)
    replace(from, {
      tabs: from.tabs.map(item => (item === previous ? tab : item)),
      selected: tab,
      opener: null,
    })
    front()
  }
  const blank = (tab: ChatTab) => {
    const { draft, files: attachments } = tab.buffer.state.get()
    return (
      tab.route.kind === 'new-chat' &&
      !tab.buffer.unsaved.get() &&
      isEmptyDraft(draft) &&
      !attachments.length &&
      !tab.buffer.uploads.state.get().length &&
      !files.state.get().tabs.some(file => file.key === tab.key) &&
      tab.folder.get() === undefined &&
      !tab.project
    )
  }
  const restoreProfiles = () => {
    if (!awaitingRoster) return
    awaitingRoster = false
    files.restoreProfiles()
    if (!pending.length) return
    const deck = state.get()
    const keys = new Set(all().map(tab => tab.key))
    const groups = deck.groups.map(strip => ({ ...strip, tabs: [...strip.tabs] }))
    const restoreSelection = new Set(groups.filter(strip => untouched.has(strip.selected)))
    for (const { pane, index, item, selected } of pending.splice(0)) {
      const strip = groups[pane] ?? groups.at(-1)
      if (!strip || !profiles.has(item.profile)) continue
      const tab = decode(item)
      if (keys.has(tab.key)) continue
      keys.add(tab.key)
      strip.tabs.splice(index, 0, tab)
      const old = strip.selected
      const temporary = untouched.has(old) && placeholders.has(old) && blank(old)
      if (temporary) strip.tabs.splice(strip.tabs.indexOf(old), 1)
      if (temporary || (selected && restoreSelection.has(strip))) strip.selected = tab
    }
    placeholders.clear()
    release()
    const focused = groups[deck.groups.indexOf(deck.active)]
    if (!focused) return
    state.set({ groups, active: focused })
    const here = route.get()
    if (here.kind === 'session' || here.kind === 'new-chat') front()
  }
  const newChat = (profile = home) => {
    const current = active.get()
    if (current.route.kind === 'new-chat' && current.profile === profile && !current.project) return front()
    replaceCurrent(fresh(profile))
  }
  const folderFor = (profile: string, folder: Folder) => {
    if (typeof folder === 'string') return connection === 'local' ? folder : undefined
    return sameOwner(owner(connection, profile), folder.owner) ? folder.path : undefined
  }
  const startIn = (
    profile: string,
    folder: Folder | null | undefined,
    project?: string,
    placement: 'stack' | 'replace' | 'auto' = 'auto',
  ) => {
    const path = folder === undefined || folder === null ? folder : folderFor(profile, folder)
    if (folder && !path) return
    const tab = make(profile, { kind: 'new-chat' }, undefined, path, project)
    const strip = state.get().active
    if (placement === 'replace' || (placement === 'auto' && blank(strip.selected))) replaceCurrent(tab)
    else append(strip, tab)
  }
  const chooseFolder = (tab: ChatTab, folder: Folder) => {
    if (active.get() !== tab || tab.route.kind !== 'new-chat') return
    const path = folderFor(tab.profile, folder)
    if (!path) return
    tab.folder.set(path)
    save()
  }
  const newTab = (strip = state.get().active) => {
    const empty = strip.tabs.find(tab => tab.profile === home && blank(tab))
    if (empty) return select(empty)
    append(strip, fresh())
  }
  const split = (strip: Group, side: Axis | Edge, moved?: ChatTab) => {
    const deck = state.get()
    const index = deck.groups.indexOf(strip)
    if (index < 0) return
    const axis = side === 'top' || side === 'bottom' || side === 'rows' ? 'rows' : 'columns'
    const next = group(moved ?? fresh())
    const rest = moved && strip.tabs.includes(moved) ? (remove(strip, moved) ?? group(fresh())) : strip
    const groups =
      side === 'top' || side === 'left'
        ? deck.groups.toSpliced(index, 1, next, rest)
        : deck.groups.toSpliced(index, 1, rest, next)
    state.set({ groups, active: next })
    splits.set(splitAt(splits.get(), index, axis))
    front()
  }
  /** Release may race a tab close or a roster update. Create only when
   * both the chosen agent and the specific destination strip still exist. */
  const placeDraft = (profile: string, strip: Group, side: DropSide, position?: number) => {
    if (!profiles.has(profile) || !state.get().groups.includes(strip)) return
    if (side === 'center') append(strip, fresh(profile), position)
    else split(strip, side, fresh(profile))
  }
  const open = (current: SessionRoute, side?: Axis | Edge, replaceTab = false) => {
    const profile = current.owner?.profile ?? home
    if (!isProfileId(profile) || (awaitingRoster && !profiles.has(profile))) return
    const existing = find(profile, current.session)
    const from = state.get().active
    if (existing) {
      if (side && from.tabs.includes(existing)) return split(from, side, existing)
      return select(existing)
    }
    const tab = make(profile, current)
    if (side) return split(from, side, tab)
    if (replaceTab) return replaceCurrent(tab)
    append(from, tab)
  }
  const promote = (draft: ChatTab, session: SessionId) => {
    // A project can be removed while the first send is connecting. It is
    // still the same tab as long as it has the originating composer.
    const tab =
      all().find(item => item.buffer === draft.buffer) ??
      closed.find(item => item.tab.buffer === draft.buffer)?.tab
    if (!tab || tab.route.kind !== 'new-chat') return
    const current = target(tab.profile, session)
    const key = refKey({ owner: owner(connection, tab.profile), sessionId: session })
    tab.buffer.moved(key)
    const next = { ...tab, key, route: current }
    panels.promote(tab, next)
    files.promote(tab, next)
    const strip = locate(tab)
    if (!strip) {
      const item = closed.find(entry => entry.tab === tab)
      if (item) item.tab = next
      return
    }
    const focused = active.get() === tab
    replace(
      strip,
      {
        tabs: strip.tabs.map(item => (item === tab ? next : item)),
        selected: strip.selected === tab ? next : strip.selected,
        opener: strip.opener === tab ? next : strip.opener,
      },
      false,
    )
    if (focused && route.get().kind === 'new-chat') front()
  }
  const restored = new WeakMap<ChatTab, RestoredDraftNotice>()
  const recoverGone = (tab: ChatTab) => {
    if (
      !persist ||
      awaitingRoster ||
      !profiles.has(tab.profile) ||
      active.get() !== tab ||
      tab.route.kind !== 'session' ||
      running(tab.profile, tab.route.session)
    )
      return
    const here = route.get()
    if (
      here.kind !== 'session' ||
      here.session !== tab.route.session ||
      (here.owner?.connection ?? 'local') !== connection ||
      (here.owner?.profile ?? home) !== tab.profile
    )
      return
    const strip = state.get().active
    const next = fresh(tab.profile)
    const moving = carryUnsent(kv, drafts, tab, next)
    if (!moving) return
    const replacement = {
      tabs: strip.tabs.map(item => (item === tab ? next : item)),
      selected: next,
      opener: strip.opener === tab ? next : strip.opener,
    }
    const deck = {
      groups: state.get().groups.map(item => (item === strip ? replacement : item)),
      active: replacement,
    }
    // The recovery copy must not become visible before its tab is durable.
    try {
      save(deck)
    } catch (error) {
      moving.cancel?.()
      throw error
    }
    if (moving.notice) restored.set(next, moving.notice)
    state.set(deck)
    front()
    moving.finish()
    panels.promote(tab, next)
    files.promote(tab, next)
  }
  const close = (tabs: readonly ChatTab[] = [active.get()], confirmed = false) => {
    if (tabs.some(tab => tab.buffer.unsaved.get())) {
      reviewUnsaved.set(true)
      return
    }
    if (
      !confirmed &&
      tabs.some(tab => tab.route.kind === 'session' && running(tab.profile, tab.route.session))
    ) {
      confirming.set(tabs)
      return
    }
    confirming.set([])
    for (const tab of tabs) {
      const from = locate(tab)
      if (!from) continue
      const deck = state.get()
      const pane = deck.groups.indexOf(from)
      if (!blank(tab)) closed.push({ tab, index: from.tabs.indexOf(tab), pane })
      const rest = remove(from, tab)
      if (rest || deck.groups.length === 1) replace(from, rest ?? group(fresh()), false)
      else {
        const groups = deck.groups.toSpliced(pane, 1)
        const neighbor = groups[pane] ?? groups.at(-1)
        if (!neighbor) continue
        state.set({ groups, active: deck.active === from ? neighbor : deck.active })
        splits.set(removeAt(splits.get(), pane))
      }
    }
    front()
  }
  const forget = (profile: string, session: SessionId) => {
    const key = refKey({ owner: owner(connection, profile), sessionId: session })
    files.forget({ profile, key })
    panels.forget(key)
    const tab = find(profile, session)
    if (tab) close([tab], true)
    for (let i = closed.length - 1; i >= 0; i--) {
      const item = closed[i]?.tab
      if (item?.profile === profile && item.route.kind === 'session' && item.route.session === session)
        closed.splice(i, 1)
    }
  }
  const rewriteTabs = (move: (tab: ChatTab) => ChatTab | null) => {
    for (let i = closed.length - 1; i >= 0; i--) {
      const item = closed[i]
      if (!item) continue
      const next = move(item.tab)
      if (next) item.tab = next
      else closed.splice(i, 1)
    }
    const deck = state.get()
    const groups = deck.groups.map(strip => {
      const moved = strip.tabs.map(move)
      if (moved.every((tab, index) => tab === strip.tabs[index])) return strip
      const tabs = moved.filter(tab => tab !== null)
      const previous = moved[strip.tabs.indexOf(strip.selected)]
      const selected = previous ?? tabs[0]
      const opener = previous && strip.opener ? moved[strip.tabs.indexOf(strip.opener)] : null
      return selected ? { tabs, selected, opener: opener ?? null } : group(fresh())
    })
    const focused = groups[deck.groups.indexOf(deck.active)]
    if (focused && groups.some((strip, i) => strip !== deck.groups[i])) state.set({ groups, active: focused })
  }
  // Only the successful deletion of this exact project releases its drafts.
  // Keep the chosen working directory and the live buffer, including uploads.
  const detachProject = (profile: string, project: string) =>
    rewriteTabs(tab =>
      tab.route.kind === 'new-chat' && tab.profile === profile && tab.project === project
        ? { ...tab, project: null }
        : tab,
    )
  const changeProfile = (from: string, to?: string) => {
    const change = profileChange(kv, connection, from, to)
    const removeOriginals = change.copyDrafts()
    const move = (tab: ChatTab) => {
      if (tab.profile !== from) return tab
      if (!to) {
        panels.forget(tab.key)
        return null
      }
      const chat = tab.route.kind === 'session' ? target(to, tab.route.session) : tab.route
      const next = make(to, chat, tab.draftId, tab.folder.get(), tab.project)
      panels.promote(tab, next)
      return next
    }
    files.changeProfile(from, to, change.rename)
    rewriteTabs(move)
    removeOriginals()
    if (route.get().kind === 'session') front()
  }
  /** Check before contacting the gateway. Apply only after its mutation commits,
   * rereading drafts because the user could edit them in another window. */
  const prepareProfileChange = (from: string, to?: string) => {
    if (from === to) return () => {}
    for (const tab of [...all(), ...closed.map(item => item.tab)]) {
      if (tab.profile !== from) continue
      if (tab.buffer.uploads.state.get().length)
        throw new Error('Finish or remove pending uploads before changing this agent.')
      tab.buffer.ensureSaved()
    }
    profileChange(kv, connection, from, to).drafts()
    return () => changeProfile(from, to)
  }
  const reopen = () => {
    const last = closed.pop()
    if (!last) return
    const existing = all().find(tab => tab.key === last.tab.key)
    if (existing) return select(existing)
    const strip = state.get().groups[last.pane] ?? state.get().active
    append(strip, last.tab, last.index)
  }
  const move = (key: string, into: Group, before?: ChatTab) => {
    const deck = state.get()
    const tab = all().find(item => item.key === key)
    if (!tab || !deck.groups.includes(into) || tab === before) return
    const from = locate(tab)
    if (!from) return
    const tabs = into.tabs.filter(item => item !== tab)
    tabs.splice(before ? tabs.indexOf(before) : tabs.length, 0, tab)
    const next = { tabs, selected: tab, opener: null }
    const rest = remove(from, tab)
    const groups = deck.groups.flatMap(strip =>
      strip === into ? [next] : strip === from ? (rest ? [rest] : []) : [strip],
    )
    state.set({ groups, active: next })
    if (from !== into && !rest) splits.set(removeAt(splits.get(), deck.groups.indexOf(from)))
    front()
  }
  const arrange = () => {
    const count = leaves(splits.get())
    const deck = state.get()
    if (count === deck.groups.length) return
    const groups = deck.groups.slice(0, count)
    while (groups.length < count) groups.push(group(fresh()))
    const last = groups.at(-1)
    if (!last) return
    const removed = deck.groups.slice(count)
    const merge = removed.includes(deck.active)
    const selected = merge ? deck.active.selected : last.selected
    const combined = {
      ...last,
      tabs: [...last.tabs, ...removed.flatMap(strip => strip.tabs)].filter(
        tab => tab === selected || !blank(tab),
      ),
      selected,
      opener: null,
    }
    groups[count - 1] = combined
    state.set({ groups, active: merge || last === deck.active ? combined : deck.active })
  }
  const follow = () => {
    const current = route.get()
    if (current.kind === 'session') open(current, undefined, true)
    if (current.kind === 'new-chat' && active.get().route.kind !== 'new-chat') newChat()
  }
  // A late inventory may resume the original selection only while the
  // fallback tab remains untouched. Keep any newer user placement.
  const untouched = new Set<ChatTab>()
  const stops: (() => void)[] = []
  const release = () => {
    untouched.clear()
    for (const stop of stops.splice(0)) stop()
  }
  if (pending.length) {
    for (const { selected } of state.get().groups) {
      untouched.add(selected)
      const off = selected.buffer.state.subscribe(() => {
        off()
        untouched.delete(selected)
        save()
      })
      stops.push(off)
    }
    stops.push(state.subscribe(release))
  }
  splits.subscribe(arrange)
  arrange()
  route.subscribe(follow)
  if (route.get().kind === 'new-chat') front()
  else follow()
  state.subscribe(save)
  if (!untouched.size) save()
  kv.subscribe(changed => {
    for (const tab of all()) tab.buffer.refresh(changed)
    for (const { tab } of closed) tab.buffer.refresh(changed)
  })
  return {
    state,
    active,
    files,
    panels,
    confirming,
    reviewUnsaved,
    unsaved,
    newChat,
    placeDraft,
    startIn,
    chooseFolder,
    newTab,
    open,
    select,
    split,
    promote,
    close,
    find,
    forget,
    detachProject,
    prepareProfileChange,
    restoreProfiles,
    recoverGone,
    restored,
    reopen,
    move,
    slot: (index: number) => {
      const tab = state.get().active.tabs[index]
      if (tab) select(tab)
    },
    cycle: (step: number) => {
      const strip = state.get().active
      const next = strip.tabs.at((strip.tabs.indexOf(strip.selected) + step) % strip.tabs.length)
      if (next) select(next)
    },
  }
}

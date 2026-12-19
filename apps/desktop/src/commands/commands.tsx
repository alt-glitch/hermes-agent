/**
 * The command layer of the app window: the palette's state, the keyboard's chords, and the acts
 * both run (`actions.ts`). Portal mounts `<Commands>` once around its content; its New chat
 * button and the chord reach the same `startAgentChat` through `useCommands`.
 */

import { composing } from '../core/ime'
import type { Session, SessionId } from '@hermes/wire'
import { createContext, useCallback, useContext, useEffect, useMemo, type ReactNode } from 'react'

import { createPinDrag } from '../sessions/pinned'
import { createProfileTransfer } from '../profiles/transfer'
import { RenameProfileDialog } from '../profiles/profile-dialogs'
import { createBotChats, type BotChats } from '../bots/chats'
import type { Route } from '../app/routes'
import { useServices, type Services } from '../app/services'
import { useProfileRail } from '../panes/visibility'
import { useStore } from '../core/react'
import { createStore, type ReadStore, type Store } from '../core/store'
import {
  actionsPressedBy,
  bindingsFrom,
  chordOfPress,
  chordsOf,
  KEYBINDS_PREF,
  typesInFields,
  type Chord,
  type UserBindings,
} from '../settings/keymap'
import { sessionTitle } from '../sessions/title'
import { UpdatePanel } from '../updates/updates'
import { focusFromWorkspace } from '../workspace/selection'
import { WorktreeDialog } from '../workspace/worktree-dialog'
import { Palette } from './palette'
import { composerTakesKey, pasteIntoComposer, typedChar, typeIntoComposer } from './type-to-focus'
import { FindBar } from './find-bar'
import type { FindRequest } from './find'
import {
  capabilityRows,
  chatRow,
  paletteGroups,
  runnable,
  settingRows,
  settingsGroup,
  type PaletteGroup,
  type PalettePage,
  type PaletteRow,
  type RowFacts,
} from './table'
import { RUNS, type CommandContext } from './actions'

interface PaletteState {
  readonly open: boolean
  readonly page: PalettePage
}

export interface CommandLayer {
  readonly pinDrag: ReturnType<typeof createPinDrag>
  readonly bots: BotChats
  readonly palette: ReadStore<PaletteState>
  /** The agent (profile) the empty chat starts with; null: the window's own. */
  readonly draftProfile: ReadStore<string | null>
  readonly context: CommandContext
  /** Run a command of `RUNS` by id; false when the table has none or the command declined. */
  run(id: string): boolean
  runRow(row: PaletteRow): void
  /** An empty chat with `profile`'s agent; by default the agent of the chat on screen. */
  newChat(profile?: string | null): void
  closePalette(): void
  backPalette(): void
}

const focusComposer = (): void => {
  globalThis.document?.querySelector<HTMLElement>('[data-pane-active="true"] [data-composer-input]')?.focus()
}

/** Call `then` once the route satisfies `ready` (now, or when it next changes to). */
const whenRoute = (route: ReadStore<Route>, ready: (route: Route) => boolean, then: () => void): void => {
  if (ready(route.get())) return then()
  const stop = route.subscribe(() => {
    if (!ready(route.get())) return
    stop()
    then()
  })
}

export const createCommandLayer = (services: Services): CommandLayer => {
  const palette: Store<PaletteState> = createStore<PaletteState>({ open: false, page: 'root' })
  const draftProfile = services.workspace.draftProfile
  const closePalette = () => palette.update(state => ({ ...state, open: false }))
  // An empty chat already on screen stays as it is (main keeps its intro and placeholder); the
  // keyboard goes to its composer either way.
  const newChat = (profile?: string | null) => {
    const now = services.route.get()
    const viewed = now.kind === 'session' ? (now.owner?.profile ?? null) : draftProfile.get()
    const next = profile === undefined ? viewed : profile
    services.workspace.tabs.newChat(next ?? services.backends.home())
    // After the route lands and the fresh composer has drawn.
    whenRoute(
      services.route,
      route => route.kind === 'new-chat',
      () => requestAnimationFrame(focusComposer),
    )
  }
  const context: CommandContext = {
    find: createStore<FindRequest | null>(null),
    transfer: createProfileTransfer(services, newChat),
    services,
    newChat,
    focusComposer,
    togglePalette: () =>
      palette.update(state => {
        if (state.open) return { ...state, open: false }
        const route = services.route.get()
        return { open: true, page: route.kind === 'page' && route.page === 'settings' ? 'settings' : 'root' }
      }),
  }
  const run = (id: string): boolean => {
    const act = RUNS[id]
    return act !== undefined && act(context) !== false
  }
  return {
    palette,
    pinDrag: createPinDrag(services),
    bots: createBotChats(services),
    draftProfile,
    context,
    run,
    runRow: row => {
      if (row.to) return palette.set({ open: true, page: row.to })
      if (!runnable(row)) return
      if (row.keepOpen !== true) closePalette()
      if (row.run !== undefined) row.run(context)
      else run(row.runs ?? row.id)
    },
    newChat,
    closePalette,
    backPalette: () =>
      palette.update(state => ({ open: true, page: state.page === 'marketplace' ? 'theme' : 'root' })),
  }
}

const Layer = createContext<CommandLayer | null>(null)

export const useCommands = (): CommandLayer => {
  const layer = useContext(Layer)
  if (layer === null) throw new Error('useCommands outside <Commands>')
  return layer
}

/**
 * Actions a plain or Shift chord still runs while the focus is in a text field (main's
 * INPUT_SAFE_ACTIONS, lib/keybinds/combo.ts): a user who binds one to a function key (F12 for the
 * shortcuts page, F5 for voice, main 352b89d466) gets it from the composer too.
 */
const INPUT_SAFE = new Set([
  'composer.modelPicker',
  'composer.voice',
  'composer.dictate',
  'keybinds.openPanel',
  'nav.commandPalette',
  'session.next',
  'session.prev',
  'view.findInPage',
])

/** A bare PageUp or PageDown: it pages the focused chat from anywhere but a control that pages itself. */
const paging = (chord: Chord): boolean => chord.length === 1 && (chord[0] === 'PgUp' || chord[0] === 'PgDn')

/** Where PageUp/PageDown already mean something: text (main keeps text navigation keys in an editable
 * target, 957a7c20cd), a list, a slider, a menu, a dialog, a terminal. */
const PAGES_ITSELF = [
  'input',
  'textarea',
  'select',
  '[contenteditable]:not([contenteditable=false])',
  '[role=slider]',
  '[role=listbox]',
  '[role=grid]',
  '[role=tree]',
  '[role=treegrid]',
  '[role=menu]',
  '[role=dialog]',
  '[role=alertdialog]',
  '[aria-modal=true]',
  '.workspace-xterm',
].join(',')

// Keys the composer reads itself (send, steer, @, /, ?, Esc): outside it they bind nothing.
const COMPOSER_OWN = new Set([
  'composer.send',
  'composer.steer',
  'composer.mention',
  'composer.slash',
  'composer.help',
  'composer.cancel',
])

/**
 * Type-to-focus (main use-keybinds.ts: an unbound printable focuses the composer and types; the soft `/`
 * of composer.focus types itself). True when the press went to the composer.
 */
const typeToComposer = (event: KeyboardEvent, chord: Chord, user: UserBindings, route: Route): boolean => {
  const typed = typedChar(event)
  if (typed === null || !composerTakesKey(event, route)) return false
  const bound = actionsPressedBy(chord, user).filter(action => !COMPOSER_OWN.has(action))
  if (bound.some(action => action !== 'composer.focus')) return false
  if (!typeIntoComposer(typed)) return false
  event.preventDefault()
  return true
}

// Printable keys belong to the focused control. Portal's [ shortcut also works
// from buttons and splitters, but never inside an editor or another open surface.
const keepForControl = (event: KeyboardEvent, chord: Chord): boolean => {
  if (!typesInFields(chord)) return false
  if (paging(chord)) return event.target instanceof Element && !!event.target.closest(PAGES_ITSELF)
  if (chord.length !== 1 || chord[0] !== '[') return event.target !== document.body
  const { target } = event
  if (event.key !== '[' || !(target instanceof HTMLElement) || target.isContentEditable) return true
  if (target.closest('input,textarea,select,[role=textbox],.workspace-xterm')) return true
  return !!document.querySelector(
    '[role=dialog],[role=alertdialog],[role=menu],[role=listbox],[aria-modal=true]',
  )
}

const useKeyboard = (layer: CommandLayer, services: Services): void => {
  useEffect(() => {
    const platform = services.bridge.boot.platform
    const onKey = (event: KeyboardEvent) => {
      if (event.defaultPrevented || composing(event)) return
      const chord = chordOfPress(event, platform)
      if (chord === null) return
      const user = bindingsFrom(services.prefs.get()[KEYBINDS_PREF])
      if (typeToComposer(event, chord, user, services.route.get())) return
      const typing = keepForControl(event, chord)
      // A held key repeats a page (main pages on every repeat); other commands run once per press.
      if (event.repeat && !paging(chord)) return
      // Readline control letters (history, clear, EOF, word erase…) belong to
      // xterm. Shifted commands and the terminal toggle still work here.
      if (
        event.ctrlKey &&
        !event.metaKey &&
        !event.altKey &&
        !event.shiftKey &&
        /^[a-z]$/i.test(event.key) &&
        event.target instanceof Element &&
        event.target.closest('.workspace-xterm')
      )
        return
      const actions = actionsPressedBy(chord, user).filter(
        action => RUNS[action] !== undefined && (!typing || INPUT_SAFE.has(action)),
      )
      if (typing && actions.length === 0) return
      // Number keys overlap in the shipped map. Explicit bindings win, followed
      // by a visible tab strip. With tabs hidden the chord picks a profile.
      const id =
        actions.find(action => Object.hasOwn(user, action)) ??
        actions.find(action => action.startsWith('view.tabSlot.') && services.workspace.layout.tabs.get()) ??
        actions[0]
      if (
        id === 'view.toggleProfileRail' &&
        (services.workspace.layout.viewport.get() === 'compact' ||
          document.querySelector('.portal-nav-resize-handle:active'))
      )
        return
      if (id === undefined) {
        if (
          chord.length === 2 &&
          chord[0] === 'Mod' &&
          chord[1] === 'L' &&
          !layer.palette.get().open &&
          focusFromWorkspace(services)
        )
          event.preventDefault()
        return
      }
      // While the palette is open its field has the keyboard; only its own chord closes it.
      if (layer.palette.get().open && id !== 'nav.commandPalette') return
      if (layer.run(id)) event.preventDefault()
    }
    const off = services.bridge.on('app.command', command => {
      if (command === 'find' && !layer.palette.get().open) layer.run('view.findInPage')
      if (command === 'close-tab' || command === 'reload') {
        const { terminals, browser, tabs } = services.workspace
        if (terminals.state.get().current?.shortcut?.(command)) return
        if (command === 'close-tab') {
          if (layer.palette.get().open) return layer.closePalette()
          if (document.querySelector('[role="dialog"],[role="alertdialog"]')) return
          return void layer.run('view.closeTab')
        }
        // A read-only job mirror or disconnected shell has no history to
        // search, but Ctrl+R there still belongs to the terminal.
        if (document.activeElement?.closest('.workspace-terminal')) return
        if (document.activeElement?.closest('.browser-panel')) {
          browser.forChat(tabs.active.get(), false)?.state.get().active.reload.get()?.()
          return
        }
        layer.run('cc.reloadWindow')
      }
      if (command === 'open-folder') layer.run('workspace.openFolder')
      if (command === 'open-updates') layer.run('cc.update')
    })
    const onPaste = (event: ClipboardEvent) => pasteIntoComposer(event, services.route.get())
    globalThis.addEventListener('keydown', onKey)
    globalThis.addEventListener('paste', onPaste)
    return () => {
      off()
      globalThis.removeEventListener('keydown', onKey)
      globalThis.removeEventListener('paste', onPaste)
    }
  }, [layer, services])
}

const EMPTY_PAGE = { sessions: [] as readonly Session[] }

/** Every profile's chats, pinned first, as rows (only once the user types). */
const chatGroups = (services: Services, t: Services['t']): readonly PaletteGroup[] => {
  const home = services.backends.home()
  const connection = services.backends.connection
  const profiles = services.profiles.state.get().value?.profiles ?? []
  const chats = profiles.flatMap(profile =>
    (services.sessions(profile.name).state.get().value ?? EMPTY_PAGE).sessions.map(session => ({
      id: session.id,
      title: sessionTitle(session),
      preview: session.preview,
      profile: profile.name,
      pinned: session.pinned,
    })),
  )
  const open =
    (profile: string, id: SessionId) =>
    (ctx: CommandContext): void =>
      ctx.services.navigate({
        kind: 'session',
        session: id,
        owner: profile === home && connection === 'local' ? null : { connection, profile },
      })
  const rows = (pinned: boolean) =>
    chats.filter(chat => chat.pinned === pinned).map(chat => chatRow(chat, open(chat.profile, chat.id)))
  return [
    { id: 'pinned', heading: t.t('sidebar.pinned'), items: rows(true) },
    { id: 'chats', heading: t.t('commandCenter.sections.sessions'), items: rows(false) },
  ].filter(group => group.items.length > 0)
}

const PaletteHost = ({ layer }: { readonly layer: CommandLayer }) => {
  const services = useServices()
  const { t, bridge, prefs } = services
  const state = useStore(layer.palette)
  const plugins = useStore(services.desktopPlugins.state, value => value.plugins)
  const profile = useStore(services.workspace.tabs.active, tab => tab.profile)
  const projects = useStore(services.workspace.projectsFor(profile).state)
  useEffect(() => {
    if (state.open && state.page === 'root' && services.backends.connection === 'local')
      void services.workspace.projectsFor(profile).reload()
  }, [state, services, profile])
  const simple = useStore(services.look, value => value.simple)
  const rail = useProfileRail()
  const logs = useStore(services.workspace.sidebar, side => side === 'logs')
  const statusBar = useStore(services.statusBarOpen)
  const chatsTab = useStore(services.chatsOpen)
  const tabs = useStore(services.workspace.layout.tabs)
  const editing = useStore(services.workspace.layout.editing)
  const terminal = useStore(services.workspace.terminals.state, value => value.visible)
  const keybinds = useStore(prefs, values => values[KEYBINDS_PREF])
  const facts = useMemo<RowFacts>(
    () => ({
      t,
      version: bridge.boot.version,
      statusBar,
      simple,
      rail,
      logs,
      chatsTab,
      tabs,
      editing,
      terminal,
      homeProfile: services.backends.home(),
      local: services.backends.connection === 'local',
      ...(projects.value && { projects: projects.value.projects }),
    }),
    [
      t,
      bridge,
      statusBar,
      simple,
      rail,
      logs,
      chatsTab,
      tabs,
      editing,
      terminal,
      services,
      projects,
      profile,
    ],
  )
  const groups = useCallback(
    (query: string): readonly PaletteGroup[] => {
      const searching = query.trim() !== ''
      if (state.page === 'settings')
        return searching ? [settingsGroup(facts), settingRows(facts)] : [settingsGroup(facts)]
      const base = paletteGroups(facts)
      const combined: PaletteGroup[] = [...base]
      for (const plugin of plugins) {
        const slots = plugin.slots.filter(slot => slot.kind !== 'status')
        if (!slots.length) continue
        combined.push({
          id: 'desktop-plugin.' + plugin.id,
          heading: 'Plugin · ' + plugin.name,
          items: slots.map(slot => ({
            id: 'desktop-plugin.' + plugin.id + '/' + slot.kind + '/' + slot.id,
            label: slot.title,
            keywords: [plugin.id, plugin.name],
            glyph: { kind: 'codicon', name: 'extensions' },
            run: () =>
              slot.kind === 'command'
                ? services.desktopPlugins.run(plugin.id, slot.id)
                : services.navigate({ kind: 'extension', path: '/plugins/' + plugin.id + '/' + slot.id }),
          })),
        })
      }
      return searching
        ? [...combined, settingRows(facts), capabilityRows(facts), ...chatGroups(services, t)]
        : combined
    },
    [facts, services, state.page, t, plugins],
  )
  const user = useMemo(() => bindingsFrom(keybinds), [keybinds])
  const chordOf = useCallback((action: string): Chord | undefined => chordsOf(action, user)[0], [user])
  return (
    <Palette
      chordOf={chordOf}
      groups={groups}
      onBack={layer.backPalette}
      onClose={layer.closePalette}
      onRun={layer.runRow}
      open={state.open}
      page={state.page}
      platform={bridge.boot.platform}
      t={t}
    />
  )
}

export const Commands = ({ children }: { readonly children: ReactNode }) => {
  const services = useServices()
  const layer = useMemo(() => createCommandLayer(services), [services])
  useEffect(() => layer.pinDrag.end, [layer])
  useKeyboard(layer, services)
  const transfer = layer.context.transfer
  const pending = useStore(transfer.pending)
  const worktree = useStore(services.workspace.worktreeOpen)
  return (
    <Layer value={layer}>
      {children}
      <PaletteHost layer={layer} />
      <UpdatePanel />
      <FindBar find={layer.context.find} />
      {worktree && <WorktreeDialog />}
      {pending !== null && (
        <RenameProfileDialog
          current=""
          importReason={pending.reason}
          onOpenChange={open => {
            if (!open) transfer.pending.set(null)
          }}
          onRename={(_from, to) => transfer.install(pending.archive, to)}
        />
      )}
    </Layer>
  )
}

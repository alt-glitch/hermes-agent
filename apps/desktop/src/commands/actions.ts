import { reportFailure } from '../notify/toasts'
import type { Project } from '@hermes/wire'
import { owner } from '../core/ids'
import type { ProfileTransfer } from '../profiles/transfer'
import { placementOf, type Page, type Route } from '../app/routes'
import type { PageDirection } from '../conversation/thread-paging'
import type { Services } from '../app/services'
import type { Store } from '../core/store'
import type { FindRequest } from './find'
import { openHud } from '../hud/handoff'
import { openProject } from '../workspace/project'
import { openScreen } from '../workspace/screen'
import { terminalAction } from '../workspace/terminals'
import { toggleMode, toggleRail, toggleTheme } from '../panes/visibility'
import { GROUPINGS } from '../sessions/view'
import { settingsRoute } from '../settings/tabs'

/** What a command reaches: the window's services and the two acts the command layer owns. */
export interface CommandContext {
  readonly find: Store<FindRequest | null>
  readonly transfer: ProfileTransfer
  readonly services: Services
  /** Start an empty chat and put the keyboard in its composer. */
  newChat(profile?: string | null): void
  togglePalette(): void
  focusComposer(): void
}

export const page =
  (name: Page, query: Readonly<Record<string, string>> = {}) =>
  (ctx: CommandContext): void =>
    ctx.services.navigate({ kind: 'page', page: name, query })

const go = (route: Route) => (ctx: CommandContext) => ctx.services.navigate(route)

const flip = (ctx: CommandContext, store: 'statusBarOpen' | 'chatsOpen'): void =>
  ctx.services[store].update(open => !open)

const profilesOf = ({ services }: CommandContext) =>
  services.profiles.state.get().value?.profiles.map(profile => profile.name) ?? []

const cycleProfile = (ctx: CommandContext, delta: number) => {
  const names = profilesOf(ctx)
  const current = names.indexOf(ctx.services.workspace.tabs.active.get().profile)
  const next = names.at((current + delta) % names.length)
  if (next) ctx.newChat(next)
}

const search = ({ services }: CommandContext) => {
  const { tabs } = services.workspace
  tabs.select(tabs.active.get())
  services.chatsOpen.set(true)
  requestAnimationFrame(() => {
    const input = document.querySelector<HTMLInputElement>('.portal-chat-search input')
    if (input) {
      input.focus()
      input.select()
    } else document.querySelector<HTMLButtonElement>('[data-open-chat-search]')?.click()
  })
}

/** A fresh draft for the selected agent. Plain clicks in simple mode replace the
 * current conversation. Tabs protect an existing draft regardless of placement. */
export const startAgentChat = (
  { services: { workspace, backends, look }, focusComposer }: CommandContext,
  profile: string,
  event?: Pick<MouseEvent, 'ctrlKey' | 'metaKey'>,
  project?: Project,
) => {
  const placement = event?.ctrlKey || event?.metaKey ? 'stack' : look.get().simple ? 'replace' : 'auto'
  workspace.tabs.startIn(
    profile,
    project?.primary_path
      ? { owner: owner(backends.connection, profile), path: project.primary_path }
      : undefined,
    project?.id,
    placement,
  )
  requestAnimationFrame(focusComposer)
}

/**
 * PageUp/PageDown for the focused tab's thread. A page drawn in place of the chats (Settings,
 * Connections) keeps the key for its own scroll: false. A pane with no thread (a new chat) takes
 * the key and nothing moves, as main's request to a session with no transcript.
 */
const pageThread = ({ services }: CommandContext, direction: PageDirection): boolean => {
  const route = services.route.get()
  if (route.kind === 'page' && placementOf(route.page) !== 'chat') return false
  services.workspace.tabs.active.get().page.set({ direction })
  return true
}

/**
 * A command's act. `false`: the press is not this command's where the keyboard is now, so the
 * key keeps its own meaning there.
 */
export type Run = (ctx: CommandContext) => boolean | void

/** Shared actions for keyboard shortcuts and command palette rows. */
export const RUNS: Readonly<Record<string, Run>> = {
  'plugins.reload': ({ services }) => {
    void services.desktopPlugins.reload().then(() => {
      const current = services.desktopPlugins.state.get()
      return services.toasts.show(
        current.problem
          ? { kind: 'error', message: current.problem }
          : { kind: 'success', message: 'Desktop plugins reloaded (' + current.plugins.length + ').' },
      )
    })
  },
  'profile.export': ctx => void ctx.transfer.pickExport(),
  'profile.import': ctx => void ctx.transfer.pickImport(),
  'profile.default': ctx => ctx.newChat(null),
  'profile.next': ctx => cycleProfile(ctx, 1),
  'profile.prev': ctx => cycleProfile(ctx, -1),
  'profile.create': page('profiles', { create: '1' }),
  'profile.toggleAll': ctx => {
    const { workspace, sessionView, backends } = ctx.services
    const profile = workspace.tabs.active.get().profile
    const all = profile !== backends.home() || !!sessionView.get().profiles.length
    sessionView.update(view => ({ ...view, profiles: all ? [] : [profile] }))
    if (all) ctx.newChat(null)
    ctx.services.chatsOpen.set(true)
  },
  ...Object.fromEntries(
    Array.from({ length: 18 }, (_, index) => [
      'profile.switch.' + (index + 1),
      (ctx: CommandContext) => {
        const profile = profilesOf(ctx)[index]
        if (profile) ctx.newChat(profile)
      },
    ]),
  ),
  'bots.new': ctx =>
    ctx.services.navigate({
      kind: 'page',
      page: 'profiles',
      query: { create: 'bot', clone: ctx.services.backends.home() },
    }),
  'session.focusSearch': search,
  'session.new': ctx => startAgentChat(ctx, ctx.services.workspace.tabs.active.get().profile),
  'session.newTab': ctx => {
    ctx.services.workspace.tabs.newTab()
    requestAnimationFrame(ctx.focusComposer)
  },
  'view.closeTab': ctx => {
    const { route, chat, navigate, workspace } = ctx.services
    if (route.get().kind === 'page') return navigate(chat.get())
    const focused = globalThis.document?.activeElement
    if (focused?.closest('.workspace-terminal')) return terminalAction(ctx.services, 'close')
    if (focused?.closest('.browser-panel'))
      return workspace.browser.closeActive(workspace.tabs.active.get(), () => workspace.sidebar.set(null))
    if (focused?.closest('.workspace-logs')) return workspace.sidebar.set(null)
    workspace.tabs.close()
  },
  'view.reopenTab': ctx => ctx.services.workspace.tabs.reopen(),
  'session.next': ctx => ctx.services.workspace.tabs.cycle(1),
  'session.prev': ctx => ctx.services.workspace.tabs.cycle(-1),
  ...Object.fromEntries(
    Array.from({ length: 9 }, (_, index) => [
      'view.tabSlot.' + (index + 1),
      (ctx: CommandContext) => ctx.services.workspace.tabs.slot(index),
    ]),
  ),
  'session.newWindow': ctx =>
    void ctx.services.bridge
      .invoke('window.openInstance', {})
      .then(undefined, reportFailure(ctx.services.toasts, ctx.services.t.t('common.error'))),
  'nav.commandPalette': ctx => ctx.togglePalette(),
  'nav.commandCenter': ctx => {
    const { route, chat, navigate } = ctx.services
    const here = route.get()
    navigate(
      here.kind === 'page' && here.page === 'command-center'
        ? chat.get()
        : { kind: 'page', page: 'command-center', query: {} },
    )
  },
  'nav.settings': go(settingsRoute('home')),
  'keybinds.openPanel': go(settingsRoute('keybinds')),
  'nav.connections': page('connections'),
  'nav.capabilities': page('capabilities'),
  'nav.messaging': page('messaging'),
  'nav.artifacts': page('artifacts'),
  'nav.cron': page('cron'),
  'nav.profiles': page('profiles'),
  'nav.agents': page('agents'),
  'nav.starmap': page('starmap'),
  'nav.designSystem': page('design-system'),
  'cc.sessionImport': page('session-import'),
  'cc.reloadWindow': () => globalThis.location.reload(),
  'appearance.theme': go(settingsRoute('config:appearance', 'theme')),
  'appearance.pets': go(settingsRoute('config:appearance', 'pet')),
  'appearance.generatePet': go(settingsRoute('config:appearance', 'pet-studio')),
  'appearance.mode': go(settingsRoute('config:appearance', 'theme')),
  'appearance.toggleMode': ctx => toggleTheme(ctx.services),
  'view.toggleSimpleMode': ctx => toggleMode(ctx.services),
  'view.toggleProfileRail': ctx => toggleRail(ctx.services),
  'view.cycleSidebarGrouping': ctx =>
    ctx.services.sessionView.update(view => ({
      ...view,
      grouping: GROUPINGS[(GROUPINGS.indexOf(view.grouping) + 1) % GROUPINGS.length] ?? 'date',
    })),
  'view.toggleTabStrip': ctx => ctx.services.workspace.layout.tabs.update(value => !value),
  'view.findInPage': ctx => ctx.find.set({ action: 'focus' }),
  'view.findNext': ctx => ctx.find.set({ action: ctx.find.get() ? 'next' : 'focus' }),
  'view.findPrevious': ctx => ctx.find.set({ action: ctx.find.get() ? 'previous' : 'focus' }),
  'view.toggleHud': ctx => openHud(ctx.services),
  'view.flipPanes': ctx => ctx.services.workspace.layout.flipped.update(value => !value),
  'layout.toggleEdit': ctx => ctx.services.workspace.layout.editing.update(value => !value),
  'layout.reset': ctx => ctx.services.workspace.layout.reset(),
  'strip.sessions': ctx => flip(ctx, 'chatsOpen'),
  'logs.toggle': ({ services }) => {
    const { tabs, sidebar } = services.workspace
    if (services.route.get().kind === 'page') {
      tabs.select(tabs.active.get())
      sidebar.set('logs')
    } else sidebar.update(side => (side === 'logs' ? null : 'logs'))
  },
  'view.toggleStatusbar': ctx => flip(ctx, 'statusBarOpen'),
  'screen.open': ({ services }) => openScreen(services, services.backends.home()),
  'workspace.openFolder': ctx => void openProject(ctx.services),
  'workspace.newWorktree': ctx => {
    if (ctx.services.backends.connection === 'local') ctx.services.workspace.worktreeOpen.set(true)
  },
  'view.toggleRightSidebar': ctx => ctx.services.workspace.toggleSidebar(),
  'view.toggleReview': ctx =>
    ctx.services.workspace.sidebar.update(panel => (panel === 'review' ? null : 'review')),
  'view.showFiles': ctx => ctx.services.workspace.sidebar.set('files'),
  'view.showBrowser': ({ services }) => {
    if (services.backends.connection !== 'local') return
    const { tabs, sidebar } = services.workspace
    if (services.route.get().kind === 'page') {
      tabs.select(tabs.active.get())
      sidebar.set('browser')
    } else sidebar.update(side => (side === 'browser' ? null : 'browser'))
  },
  'view.showTerminal': ctx => terminalAction(ctx.services, 'toggle'),
  'view.newTerminal': ctx => terminalAction(ctx.services, 'new'),
  'view.nextTerminal': ctx => terminalAction(ctx.services, 'next'),
  'view.prevTerminal': ctx => terminalAction(ctx.services, 'previous'),
  'view.closeTerminal': ctx => terminalAction(ctx.services, 'close'),
  'view.toggleSidebar': ctx => flip(ctx, 'chatsOpen'),
  'composer.focus': ctx => ctx.focusComposer(),
  'conversation.scrollPageUp': ctx => pageThread(ctx, -1),
  'conversation.scrollPageDown': ctx => pageThread(ctx, 1),
  'cc.update': ctx => ctx.services.updates.open.set(true),
  'cc.restart': ctx => ctx.services.confirmRestart.set(true),
}

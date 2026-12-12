/**
 * The composer's completion list, for `/` and `@`: which rows the trigger under the caret offers,
 * the highlighted row, the keys that move and pick, and what a pick puts in the draft.
 *
 * Commands come from `commands.list` (scoped to profile and workspace, `Services.slashCommands`); paths from
 * `files.complete`, latest wins (T7: a slow answer for `@sr` never replaces the one for `@src/`).
 * The list draws into the shell's completion host (after the window controls, where main's
 * portalled list sits), placed above the composer, or below it when there is no room above.
 */

import type { Command, SessionId } from '@hermes/wire'
import {
  createContext,
  Fragment,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
  type RefObject,
} from 'react'
import { createPortal } from 'react-dom'

import { useChatTab } from '../app/chat-profile'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { createResource } from '../core/latest'
import { Codicon } from '../ui/icon'
import { asksPaths, atRows, enterFolder, refText, type AtRow } from './at'
import type { Chip, Draft, Segment } from './draft'
import { appearancePrefs } from '../profiles/appearance'
import { skinRows } from './skin'
import { desktopCommands, slashRows, type SlashRow } from './slash'
import { findTrigger, sameTrigger, type Trigger } from './trigger'
import './completion.css'

export type Item = { readonly kind: 'command'; readonly row: SlashRow } | AtRow

/** Where a shell wants the list drawn (main portals it to the end of the shell). */
export const CompletionHost = createContext<HTMLElement | null>(null)

export interface Completion {
  readonly trigger: Trigger | null
  readonly items: readonly Item[]
  readonly active: number
  readonly loading: boolean
  /** Arrows, Enter, Tab and Escape while the list is open; true when the key was the list's. */
  keyDown(event: KeyboardEvent): boolean
  pick(item: Item, how: 'enter' | 'tab'): void
  hover(index: number): void
  /** The commands the profile offers (for reading a sent line). */
  readonly commands: readonly Command[]
}

/** A pick, as an edit of the draft: replace [from, to) with `insert`; `open` keeps the list up. */
export interface Edit {
  readonly from: number
  readonly to: number
  readonly insert: readonly Segment[]
}

const chip = (kind: 'command' | 'ref', label: string, text: string): Segment => ({
  kind: 'chip',
  chip: { id: crypto.randomUUID(), kind, label, text, status: 'ready', href: null } satisfies Chip,
})

/** What picking `item` for `trigger` does to the draft. */
export const editFor = (trigger: Trigger, item: Item, how: 'enter' | 'tab'): Edit => {
  const range = { from: trigger.from, to: trigger.to }
  switch (item.kind) {
    case 'command': {
      const name = `/${item.row.name}`
      // A command that takes arguments stays text, so its arguments follow it on the line.
      return item.row.command.args === ''
        ? { ...range, insert: [chip('command', name, name), { kind: 'text', text: ' ' }] }
        : { ...range, insert: [{ kind: 'text', text: `${name} ` }] }
    }
    case 'handle':
      return { ...range, insert: [{ kind: 'text', text: item.text + ' ' }] }
    case 'starter':
      return { ...range, insert: [{ kind: 'text', text: item.text }] }
    case 'path': {
      // Tab walks into a folder (its entries list next); Enter and a click take it.
      if (how === 'tab' && item.ref === 'folder') {
        const scope = trigger.kind === 'at' ? trigger.scope : null
        return { ...range, insert: [{ kind: 'text', text: enterFolder(item.path, scope) }] }
      }
      return { ...range, insert: [chip('ref', item.label, refText(item)), { kind: 'text', text: ' ' }] }
    }
    default: {
      const _exhaustive: never = item
      return _exhaustive
    }
  }
}

export const useCompletion = (input: {
  readonly draft: Draft
  readonly caret: number | null
  readonly profile: string | null
  /** The chat's folder for `@` paths; null: the agent's working directory. */
  readonly cwd: string | null
  readonly session: SessionId | null
  readonly apply: (edit: Edit) => void
}): Completion => {
  const { t, backends, slashCommands, profiles, prefs, kv } = useServices()
  const preferences = useStore(prefs)
  const roster = useStore(profiles.state, state => state.value?.profiles)
  const { draft, caret, profile, cwd, session, apply } = input
  const found = caret === null ? null : findTrigger(draft, caret)
  const [dismissed, setDismissed] = useState<Trigger | null>(null)
  const trigger = found !== null && sameTrigger(found, dismissed) ? null : found

  const commandsResource = slashCommands(profile, cwd)
  const server = useStore(commandsResource.state, s => s.value?.commands ?? NO_COMMANDS)
  const commands = useMemo(() => desktopCommands(server), [server])
  const commandsStatus = useStore(commandsResource.state, s => s.status)
  const wantsCommands = trigger?.kind === 'slash'
  useEffect(() => {
    if (wantsCommands) void commandsResource.load(profile ?? '')
  }, [wantsCommands, commandsResource, profile])

  const reference = trigger?.kind === 'at' ? (trigger.scope ?? 'any') : 'any'
  const paths = useMemo(
    () =>
      createResource(async (prefix: string) => {
        const client = await backends.client(profile)
        return (await client.call('files.complete', { prefix, cwd, reference, session, limit: 30 })).items
      }),
    [backends, profile, cwd, reference, session],
  )
  const pathState = useStore(paths.state)
  const pathScope = trigger?.kind === 'at' && asksPaths(trigger.scope, trigger.query) ? trigger.query : null
  useEffect(() => {
    if (pathScope !== null) void paths.load(pathScope)
  }, [paths, pathScope])

  const items: readonly Item[] = useMemo(() => {
    if (trigger === null) return []
    if (trigger.kind === 'slash') {
      const skin = commands.find(command => command.name === 'skin')
      const rows =
        skin && /^skin /i.test(trigger.query)
          ? skinRows(
              appearancePrefs(preferences, kv),
              backends.connection === 'local' ? (profile ?? backends.home()) : 'default',
              trigger.query.slice(5),
              skin,
            )
          : slashRows(t, commands, trigger.query)
      return rows.map(row => ({ kind: 'command', row }))
    }
    const answered = pathState.scope === pathScope && pathState.value !== null ? pathState.value : null
    return atRows(trigger.scope, trigger.query, answered, roster)
  }, [t, trigger, commands, pathState, pathScope, roster, preferences, kv, profile, backends])
  const loading =
    trigger?.kind === 'slash'
      ? commandsStatus !== 'ready' && server.length === 0
      : pathScope !== null && pathState.status === 'loading'

  const [active, setActive] = useState(0)
  const key = trigger === null ? '' : `${trigger.kind}:${trigger.from}:${trigger.query}`
  useEffect(() => setActive(0), [key])
  const shown = Math.min(active, Math.max(0, items.length - 1))

  const pick = (item: Item, how: 'enter' | 'tab'): void => {
    if (trigger === null) return
    setDismissed(null)
    apply(editFor(trigger, item, how))
  }

  return {
    trigger,
    items,
    active: shown,
    loading,
    commands,
    hover: setActive,
    pick,
    keyDown: event => {
      if (trigger === null || event.nativeEvent.isComposing) return false
      if (event.key === 'Escape') {
        setDismissed(trigger)
        return true
      }
      if (items.length === 0) return false
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        const step = event.key === 'ArrowDown' ? 1 : -1
        setActive((shown + step + items.length) % items.length)
        return true
      }
      if ((event.key === 'Enter' && !event.shiftKey) || event.key === 'Tab') {
        const item = items[shown]
        if (item === undefined) return false
        // Enter runs an already complete local theme command. Tab still opens its options.
        if (
          event.key === 'Enter' &&
          trigger.kind === 'slash' &&
          item.kind === 'command' &&
          item.row.command.name === 'skin' &&
          trigger.query.trim().toLowerCase() === item.row.name.toLowerCase()
        )
          return false
        pick(item, event.key === 'Tab' ? 'tab' : 'enter')
        return true
      }
      return false
    },
  }
}

const NO_COMMANDS: readonly Command[] = []

const ICONS = {
  handle: 'account',
  command: 'terminal',
  skill: 'zap',
  file: 'file',
  folder: 'folder',
  url: 'globe',
  image: 'file-media',
  tool: 'tools',
  git: 'git-branch',
} as const

const look = (
  item: Item,
): { readonly ref: keyof typeof ICONS; readonly name: string; readonly description: string } => {
  switch (item.kind) {
    case 'command':
      return {
        ref: item.row.command.category === 'Skills' ? 'skill' : 'command',
        name: `/${item.row.name}`,
        description: item.row.description,
      }
    case 'handle':
      return { ref: 'handle', name: item.text, description: item.description }
    case 'starter':
      return { ref: item.ref, name: item.text, description: item.description }
    case 'path':
      return { ref: item.ref, name: item.label, description: '' }
    default: {
      const _exhaustive: never = item
      return _exhaustive
    }
  }
}

interface Box {
  readonly left: number
  readonly top: number
  readonly maxHeight: number
}

const REM = 16
const WIDTH = 20 * REM
const MAX_HEIGHT = 22 * REM
const GAP = 0.25 * REM
const EDGE = 0.5 * REM
const MIN_ABOVE = 10 * REM

/** Above the anchor, or below it when little fits above and more below; never off the window. */
const place = (anchor: DOMRect, content: number): Box => {
  const viewportHeight = document.documentElement.clientHeight
  const viewportWidth = document.documentElement.clientWidth
  const above = anchor.top - GAP - EDGE
  const below = viewportHeight - anchor.bottom - GAP - EDGE
  const wanted = Math.min(content, MAX_HEIGHT)
  // Main's list opens above the composer and flips only when too little of it would fit there.
  const down = above < Math.min(wanted, MIN_ABOVE) && below > above
  const maxHeight = Math.max(0, Math.min(MAX_HEIGHT, down ? below : above))
  const top = down
    ? Math.min(anchor.bottom + GAP, viewportHeight - EDGE)
    : Math.max(EDGE, anchor.top - GAP - Math.min(content, maxHeight))
  const left = Math.min(
    Math.max(EDGE, anchor.left + EDGE),
    viewportWidth - Math.min(WIDTH, viewportWidth - 2 * EDGE) - EDGE,
  )
  return { left, top, maxHeight }
}

export const CompletionList = ({
  completion,
  anchor,
}: {
  readonly completion: Completion
  /** The composer the list sits against. */
  readonly anchor: RefObject<HTMLElement | null>
}) => {
  const { t } = useServices()
  const host = useContext(CompletionHost)
  const list = useRef<HTMLDivElement>(null)
  const [box, setBox] = useState<Box | null>(null)
  const { trigger, items, active, loading } = completion
  useLayoutEffect(() => {
    const element = list.current
    const target = anchor.current
    if (element === null || target === null) return
    const next = place(target.getBoundingClientRect(), element.scrollHeight)
    setBox(previous =>
      previous !== null &&
      previous.left === next.left &&
      previous.top === next.top &&
      previous.maxHeight === next.maxHeight
        ? previous
        : next,
    )
  })
  useEffect(() => {
    const row = list.current?.querySelector<HTMLElement>('[data-highlighted]')
    if (active === 0 && list.current !== null) list.current.scrollTop = 0
    else row?.scrollIntoView({ block: 'nearest' })
  }, [active])
  if (trigger === null) return null
  let lastGroup: string | null = null
  const drawn = (
    <div
      className="completion-list"
      data-state="open"
      onMouseDown={event => event.preventDefault()}
      ref={list}
      role="listbox"
      style={
        box === null ? { visibility: 'hidden' } : { left: box.left, top: box.top, maxHeight: box.maxHeight }
      }
    >
      {items.length === 0 ? (
        loading ? (
          <div className="completion-loading">{t.t('composer.lookupLoading')}</div>
        ) : (
          <div className="completion-empty">
            <p>{t.t('composer.lookupNoMatches')}</p>
            <p>
              {t.t('composer.lookupTry')}{' '}
              {trigger.kind === 'at' ? (
                <>
                  <span className="completion-mono">@file:</span> {t.t('composer.lookupOr')}{' '}
                  <span className="completion-mono">@folder:</span>.
                </>
              ) : (
                <>
                  <span className="completion-mono">/help</span>.
                </>
              )}
            </p>
          </div>
        )
      ) : (
        items.map((item, index) => {
          const shown = look(item)
          const group = item.kind === 'command' ? item.row.group : null
          const header = group !== null && group !== lastGroup
          const first = lastGroup === null
          lastGroup = group ?? lastGroup
          return (
            <Fragment key={`${index}:${shown.name}`}>
              {header && (
                <div className="completion-group" data-first={first ? '' : undefined}>
                  {group}
                </div>
              )}
              <button
                className="completion-row"
                data-highlighted={index === active ? '' : undefined}
                onClick={() => completion.pick(item, 'enter')}
                onMouseEnter={() => completion.hover(index)}
                type="button"
              >
                <span className="completion-icon" data-ref={shown.ref}>
                  <Codicon name={ICONS[shown.ref]} />
                </span>
                <span className="completion-name">{shown.name}</span>
                {shown.description !== '' && (
                  <span className="completion-description">{shown.description}</span>
                )}
              </button>
            </Fragment>
          )
        })
      )}
    </div>
  )
  return createPortal(drawn, host ?? document.body)
}

/** The session a chat's `@` paths complete in: its folder, when the list knows it. */
export const useChatFolder = (session: SessionId | null, profile: string): string | null => {
  const { sessions, workspace } = useServices()
  const list = sessions(profile)
  const chosen = useStore(useChatTab().folder)
  const fallback = useStore(workspace.defaultDir, d => d.value)
  const folder = chosen === undefined ? fallback : chosen
  return useStore(list.state, s =>
    session === null ? folder : (s.value?.sessions.find(row => row.id === session)?.cwd ?? null),
  )
}

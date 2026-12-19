/**
 * One Portal conversation: the agent's label, each prompt
 * and its response (live rows while the turn runs, folded work and the answer once it settles),
 * the questions waiting on the user (approval, clarify) and the timeline beside the thread.
 * Everything drawn comes from the session's transcript through `project`.
 */

import type { MessageId, Prompt } from '@hermes/wire'
import {
  createContext,
  memo,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type FocusEvent,
  type ReactNode,
} from 'react'
import { stopTurn } from './stop'
import { useStickToBottom } from 'use-stick-to-bottom'

import { useServices } from '../app/services'
import { useConfigValue } from '../settings/fields'
import { REASONING_KEY } from '../settings/presentation'
import { useChatTab } from '../app/chat-profile'
import { emptyDraft, insertText } from '../composer/draft'
import { openChatTab, runAction } from '../menus/session-actions'
import { InlineDelivery } from '../artifacts/inline-delivery'
import { ThreadGallery } from '../artifacts/gallery'
import { AssistantMessage } from '../artifacts/card'
import { createStore, derive } from '../core/store'
import { useStore } from '../core/react'
import type { LiveSession } from '../session/live'
import type { Row } from '../transcript/types'
import { prompts as openPrompts, shownStatus, thread } from '../transcript/view'
import { Codicon } from '../ui/icon'
import { clockTime } from '../ui/time'
import { ReadAloud } from '../voice/read-aloud'
import { Markdown, withDeliveries } from './markdown'
import { ThreadSession } from './thread-session'
import { useReaderTakeover } from './reader-takeover'
import { useThreadPaging } from './thread-paging'
import { CommandQuestionCard } from './command-question'
import { JumpToBottom, Timeline, useHistoryNavigation } from './timeline'
import { PromptCard } from './prompt-card'
import { EditAsk, PromptRow, RerunContext, resent, type PinState, type Rerun } from './prompt-row'
import { FailureCard } from './failure-card'
import { project, workDuration, type Block, type Item, type PromptBlock, type ResponseBlock } from './project'
import { toolLineTitle } from './tool-title'
import { ChangedFiles } from './changed-files'
import { streamFlushed } from './stream-flush'
import { InPageScroll } from './in-page'
import { ReviewNote, reviewOf } from './review-note'
import { Disclosures, useDisclosure } from './disclosure'
import {
  shareTurns,
  threadBridge,
  turnHolds,
  turnsOf,
  useThreadWindow,
  type ThreadBridge,
  type Turn,
} from './thread-window'
import './thread.css'
import { useAgentName } from '../profiles/agent-name'
import { AgentOrb } from '../ui/agent-orb'

const replies = withDeliveries(InlineDelivery)

/** Seconds since `from` (ms), ticking once a second while shown. */
const useElapsed = (from: number | null): number => {
  const { clock } = useServices()
  const [now, setNow] = useState(() => clock())
  useEffect(() => {
    if (from === null) return
    const timer = setInterval(() => setNow(clock()), 1000)
    return () => clearInterval(timer)
  }, [from, clock])
  return from === null ? 0 : Math.max(0, Math.floor((now - from) / 1000))
}

const ScaffoldLine = ({
  label,
  detail,
  open,
  onToggle,
  disabled,
  status,
  name,
}: {
  readonly label: string
  readonly detail?: ReactNode
  readonly open?: boolean
  readonly onToggle?: () => void
  readonly disabled?: boolean
  readonly status?: string
  readonly name?: string
}) => (
  <div className="scaffold">
    <div className="scaffold-row">
      <button
        aria-expanded={onToggle === undefined ? undefined : open}
        aria-label={name}
        className="scaffold-button"
        disabled={disabled}
        onClick={onToggle}
        type="button"
      >
        <span className="scaffold-label-group">
          {status !== undefined && <span aria-label={status} className="scaffold-spinner" role="status" />}
          <span className="scaffold-label">{label}</span>
          {detail}
        </span>
        <span aria-hidden className="scaffold-chevron" data-open={open === true}>
          <Codicon name="chevron-right" />
        </span>
      </button>
    </div>
  </div>
)

/** Seconds a live step has run, as main's tickers draw them ("0" "s" in two spans). */
const Ticker = ({ since }: { readonly since: number | null }) => {
  const elapsed = useElapsed(since)
  return (
    <span className="work-ticker">
      <span className="work-ticker-inner">
        <span className="work-ticker-digits">
          <span>{elapsed}</span>
          <span>s</span>
        </span>
      </span>
    </span>
  )
}

const ReasoningLine = ({
  item,
  since,
}: {
  readonly item: Extract<Item, { kind: 'reasoning' }>
  readonly since: number | null
}) => {
  const { t, prefs, look, settings } = useServices()
  const { profile } = useChatTab()
  useEffect(() => settings.open(profile), [settings, profile])
  const enabled = useConfigValue('display.show_reasoning', profile).value
  const collapsed = useStore(prefs, values => values[REASONING_KEY] !== 'false')
  const simple = useStore(look, value => value.simple)
  const [manual, setOpen] = useDisclosure(`${item.key}/open`)
  const open = manual ?? (!simple && !collapsed)
  if (enabled === false || enabled === 'false') return null
  const label = item.streaming ? t.t('assistant.thread.thinking') : t.t('assistant.thread.thoughtBriefly')
  return (
    <div className="work-line work-reasoning">
      <ScaffoldLine
        detail={!open && <span className="scaffold-detail">{item.text}</span>}
        label={label}
        onToggle={() => setOpen(!open)}
        open={open}
      />
      {item.streaming && <Ticker since={since} />}
      {open && <div className="work-reasoning-body">{item.text}</div>}
    </div>
  )
}

/** Tools whose row opens on its input while it runs (the command); others have nothing to show yet. */
const SHOWS_INPUT: ReadonlySet<string> = new Set(['terminal', 'execute_code'])

const ToolLine = ({
  item,
  timings,
}: {
  readonly item: Extract<Item, { kind: 'tool' }>
  readonly timings: Timings
}) => {
  const { t } = useServices()
  const { tool } = item
  const running = tool.status === 'running'
  const started = timings.started.get(tool.call) ?? null
  const title = toolLineTitle(t, tool)
  // Old tool output stays at its end state (the title and how long it took) until the reader opens it.
  const [opened, setOpen] = useDisclosure(`${tool.key}/open`)
  const [dismissed, setDismissed] = useDisclosure(`${tool.key}/dismissed`)
  const open = opened ?? false
  if (dismissed === true) return null
  if (running)
    return (
      <div className="work-line work-tool" data-message-id={item.message} data-status="running">
        <ScaffoldLine
          disabled={!SHOWS_INPUT.has(tool.name)}
          label={title}
          name={`${t.t('assistant.tool.statusRunning')} ${title}`}
          status={t.t('assistant.tool.statusRunning')}
        />
        <Ticker since={started} />
      </div>
    )
  const finished = timings.finished.get(tool.call)
  const took =
    started !== null && finished !== undefined ? `${((finished - started) / 1000).toFixed(1)}s` : null
  return (
    <div
      className="work-line work-tool"
      data-message-id={item.message}
      data-end={tool.end}
      data-status={tool.status}
    >
      <ScaffoldLine
        detail={took !== null && <span className="scaffold-duration">{took}</span>}
        label={title}
        onToggle={() => setOpen(!open)}
        open={open}
      />
      <span className="work-dismiss-slot">
        <button
          aria-label={t.t('statusStack.dismiss')}
          className="work-dismiss"
          data-open={open}
          onClick={() => setDismissed(true)}
          type="button"
        >
          <Codicon name="close" />
        </button>
      </span>
      {open && tool.result !== null && <pre className="work-tool-output">{tool.result}</pre>}
    </div>
  )
}

const ItemView = ({
  item,
  timings,
  live,
}: {
  readonly item: Item
  readonly timings: Timings
  readonly live: boolean
}) => {
  const asked = useContext(AskedCalls)
  switch (item.kind) {
    case 'reasoning':
      return <ReasoningLine item={item} since={timings.started.get(item.key) ?? null} />
    case 'tool':
      // A call the agent is asking about shows in the approval region, with its card.
      return asked.has(item.tool.call) ? null : <ToolLine item={item} timings={timings} />
    case 'text':
      return (
        <div className="response-text" data-message-id={item.message}>
          <AssistantMessage value={item.message}>
            <Markdown live={live} text={item.text} components={replies} />
          </AssistantMessage>
        </div>
      )
  }
}

const action = (
  label: string,
  icon: 'git-branch' | 'copy' | 'refresh',
  run: (() => void) | null,
  disabled: boolean,
) => (
  <button
    aria-label={label}
    className="response-action"
    disabled={disabled}
    onClick={run ?? undefined}
    type="button"
  >
    <Codicon name={icon} />
  </button>
)

const Footer = ({ block, live }: { readonly block: ResponseBlock; readonly live: boolean }) => {
  const { t, clock, bridge } = useServices()
  const branch = useContext(BranchFrom)
  const rerun = useContext(RerunContext)
  const prompt = block.prompt
  const from = prompt?.stored ?? null
  return (
    <div className="response-footer">
      <div className="response-footer-row">
        {!live && block.timed && block.seconds !== null && (
          <span className="response-took">{`⏱ ${workDuration(block.seconds)}`}</span>
        )}
        <div className="response-actions">
          <div className="response-actions-row">
            <time className="response-time">
              {clockTime(block.at ?? Math.floor(clock() / 1000), t.locale, clock())}
            </time>
            {action(t.t('assistant.thread.branchNewChat'), 'git-branch', () => branch(block.through), live)}
            {action(
              t.t('assistant.thread.copy'),
              'copy',
              () => bridge.send('clipboard.writeText', { text: block.copy }),
              false,
            )}
            <ReadAloud block={block} />
            {action(
              t.t('assistant.thread.refresh'),
              'refresh',
              () => {
                if (prompt !== null && from !== null) void rerun(from, prompt.text, prompt.attachments)
              },
              live || from === null,
            )}
          </div>
        </div>
      </div>
    </div>
  )
}

const Loading = ({ since }: { readonly since: number | null }) => {
  const { t } = useServices()
  const elapsed = useElapsed(since)
  return (
    <div aria-label={t.t('assistant.thread.loadingResponse')} className="response-loading" role="status">
      <span aria-hidden className="response-loading-mark" />
      <span aria-hidden className="response-loading-time">
        <span>{elapsed}</span>
        <span>s</span>
      </span>
    </div>
  )
}

const ResponseView = ({
  block,
  timings,
  target,
}: {
  readonly block: ResponseBlock
  readonly timings: Timings
  readonly target: MessageId | null
}) => {
  const { t } = useServices()
  const [opened, setOpen] = useDisclosure(`${block.key}/fold`)
  const open = opened ?? false
  const fold = block.fold
  useLayoutEffect(() => {
    if (!open && target && fold?.work.some(item => item.kind !== 'reasoning' && item.message === target))
      setOpen(true)
  }, [fold, target, open, setOpen])
  const hasText = block.items.some(item => item.kind === 'text')
  return (
    <div className="response" data-live={block.live}>
      {fold !== null && (
        <div className="work-line work-fold">
          <ScaffoldLine
            label={
              block.seconds === null
                ? t.t('assistant.thread.worked')
                : t.t('assistant.thread.workedFor', { duration: workDuration(block.seconds) })
            }
            onToggle={() => setOpen(!open)}
            open={open}
          />
        </div>
      )}
      <div className="response-body">
        {(fold === null ? block.items : open ? fold.work : []).map(item => (
          <ItemView item={item} key={item.key} live={block.live} timings={timings} />
        ))}
        {fold !== null && fold.answer !== null && (
          <ItemView item={fold.answer} live={block.live} timings={timings} />
        )}
        {(hasText || !block.live) && <Footer block={block} live={block.live} />}
        {block.edits && <ChangedFiles edits={block.edits} />}
      </div>
    </div>
  )
}

/**
 * How much of the conversation a host has room for. `compact` (the HUD, a narrow window): no
 * timeline rail, and in the portal shell each prompt offers the pin (main's
 * `usePromptPinOffered`: the redesign at the compact width, or anywhere while unpinned).
 */
export type ThreadDensity = 'full' | 'compact'

/** Prompts stay pinned to the top while their reply scrolls; only an explicit 'false' unpins (main's key). */
const PROMPT_PIN_KEY = 'hermes.desktop.promptPinned'

/** Offered in the portal shell at the compact width, and anywhere once unpinned (the way back). */
const usePinState = (density: ThreadDensity): PinState | null => {
  const { kv } = useServices()
  const [pinned, setPinned] = useState(() => kv.get(PROMPT_PIN_KEY) !== 'false')
  const offered = density === 'compact' || !pinned
  return useMemo(
    () =>
      offered
        ? {
            pinned,
            toggle: () => {
              kv.set(PROMPT_PIN_KEY, String(!pinned))
              setPinned(!pinned)
            },
          }
        : null,
    [offered, pinned, kv],
  )
}

const BlockView = ({
  block,
  prompt,
  target,
  timings,
  onStop,
  pin,
}: {
  readonly block: Block
  /** Its turn's prompt: what a failed turn's Retry or Edit acts on. */
  readonly prompt: PromptBlock | null
  readonly target: MessageId | null
  readonly timings: Timings
  readonly onStop: () => void
  readonly pin: PinState | null
}) => {
  const { t } = useServices()
  switch (block.kind) {
    case 'prompt':
      if (block.widget)
        return (
          <details className="widget-receipt" data-message-id={block.stored}>
            <summary>
              <Codicon name="browser" /> {block.widget.split(/[\\/]/).at(-1)}
            </summary>
            <small>{block.widget}</small>
            <p>{block.text}</p>
          </details>
        )
      return <PromptRow block={block} onStop={onStop} pin={pin} />
    case 'response':
      return <ResponseView block={block} timings={timings} target={target} />
    case 'turn-end':
      return block.outcome === 'failed' || block.outcome === 'truncated' ? (
        <FailureCard block={block} prompt={prompt} />
      ) : (
        <TurnEndView error={block.error} outcome={block.outcome} />
      )
    case 'notice': {
      if (block.command !== null) return <CommandOutput command={block.command} output={block.text} />
      const review = reviewOf(block.text)
      if (review !== null) return <ReviewNote review={review} />
      return (
        <div className="thread-notice" data-level={block.level}>
          {block.text}
        </div>
      )
    }
    case 'gap':
      return <div aria-label={t.t('assistant.thread.showEarlier')} className="thread-gap" role="status" />
  }
}

/** One turn of the windowed thread; drawn again only when its blocks or the thread's state change, not on scroll. */
const TurnView = memo(
  ({
    turn,
    target,
    timings,
    onStop,
    pin,
  }: {
    readonly turn: Turn
    readonly target: MessageId | null
    readonly timings: Timings
    readonly onStop: () => void
    readonly pin: PinState | null
  }) =>
    turn.blocks.map(block => (
      <BlockView
        block={block}
        key={block.key}
        onStop={onStop}
        pin={pin}
        prompt={turn.blocks.find((b): b is PromptBlock => b.kind === 'prompt') ?? null}
        target={target}
        timings={timings}
      />
    )),
)

/**
 * The turns near the viewport, between paddings standing for the rest. Its own component: a scroll
 * redraws this list (and only the turns entering it), not the thread around it.
 */
const TurnList = ({
  turns,
  scroller,
  bridge,
  target,
  timings,
  onStop,
  pin,
}: {
  readonly turns: readonly Turn[]
  readonly scroller: HTMLElement | null
  readonly bridge: ThreadBridge
  readonly target: MessageId | null
  readonly timings: Timings
  readonly onStop: () => void
  readonly pin: PinState | null
}) => {
  'use no memo'
  const { list, listRef, keep } = useThreadWindow(turns, scroller, bridge)
  const shown = list.getVirtualItems()
  const margin = list.options.scrollMargin
  const before = Math.max(0, (shown[0]?.start ?? margin) - margin)
  const after = Math.max(0, list.getTotalSize() - ((shown.at(-1)?.end ?? margin) - margin))
  return (
    <div
      className="thread-turns"
      onBlur={(event: FocusEvent) => {
        if (!(event.relatedTarget instanceof Node && event.currentTarget.contains(event.relatedTarget)))
          keep(null)
      }}
      onFocus={(event: FocusEvent) => {
        const turn =
          event.target instanceof Element ? event.target.closest<HTMLElement>('.thread-turn') : null
        const key = turn?.dataset['turn']
        if (key !== undefined) keep(key)
      }}
      ref={listRef}
      style={{ paddingTop: before, paddingBottom: after }}
    >
      {shown.map((item, at) => {
        const turn = turns[item.index]
        // A turn kept mounted away from the window (it holds focus) sits at its own place: the
        // turns it skips are a margin, as the paddings stand for the rest.
        const previous = shown[at - 1]
        const skipped = previous === undefined ? 0 : item.start - previous.end
        return (
          turn && (
            <div
              className="thread-turn"
              data-index={item.index}
              data-turn={turn.key}
              key={item.key}
              ref={list.measureElement}
              style={skipped > 0 ? { marginTop: skipped } : undefined}
            >
              <TurnView onStop={onStop} pin={pin} target={target} timings={timings} turn={turn} />
            </div>
          )
        )
      })}
    </div>
  )
}

/**
 * A slash command's output, as main draws its slash-status row: the command in mono, centred with
 * a one-line output after a dot, or above a multi-line output kept as written.
 */
const CommandOutput = ({ command, output }: { readonly command: string; readonly output: string }) => {
  const text = output.trim()
  const multiline = text.includes('\n')
  return (
    <div className="thread-command" data-multiline={multiline ? '' : undefined}>
      <span className="thread-command-name">{command}</span>
      {text !== '' &&
        (multiline ? (
          <span className="thread-command-output">{text}</span>
        ) : (
          <>
            <span aria-hidden className="thread-command-dot">
              ·
            </span>
            <span className="thread-command-output">{text}</span>
          </>
        ))}
    </div>
  )
}

const TurnEndView = ({ outcome, error }: { readonly outcome: string; readonly error: string | null }) => {
  const { t } = useServices()
  if (outcome === 'interrupted')
    return <div className="turn-end turn-end-stopped">{t.t('assistant.thread.responseStopped')}</div>
  if (outcome === 'answered') return null
  return (
    <div className="turn-end turn-end-failed" role="alert">
      <div className="turn-end-title">{t.t('assistant.thread.errorLayers.generic')}</div>
      <div className="turn-end-body">{error ?? t.t('assistant.thread.errorLayerBodies.generic')}</div>
    </div>
  )
}

const AskedCalls = createContext<ReadonlySet<string>>(new Set())

/** Branch the open chat into a new one through a message, and open it. */
const BranchFrom = createContext<(through: MessageId | null) => void>(() => undefined)

/** When this window saw each tool call start and finish (the wire carries no tool timings). */
export interface Timings {
  readonly started: ReadonlyMap<string, number>
  readonly finished: ReadonlyMap<string, number>
}

const useTimings = (live: LiveSession, rows: readonly Row[]): Timings => {
  const { clock } = useServices()
  const ref = useRef<{ started: Map<string, number>; finished: Map<string, number> }>({
    started: new Map(),
    finished: new Map(),
  })
  const tools = useStore(live.transcript, t => t.turn?.tools ?? null)
  for (const row of rows)
    if (row.kind === 'assistant' && row.state === 'streaming' && row.reasoning !== '') {
      const key = `${row.key}/reasoning`
      if (!ref.current.started.has(key)) ref.current.started.set(key, clock())
    }
  for (const tool of tools ?? []) {
    if (!ref.current.started.has(tool.call)) ref.current.started.set(tool.call, clock())
    if (tool.status !== 'running' && !ref.current.finished.has(tool.call))
      ref.current.finished.set(tool.call, clock())
  }
  return ref.current
}

export const AgentChip = ({ profile }: { readonly profile: string }) => (
  <div className="thread-agent">
    <button className="thread-agent-chip" type="button">
      <AgentOrb className="thread-agent-avatar" profile={profile} />
      <span className="thread-agent-name">{useAgentName(profile)}</span>
    </button>
  </div>
)

export const Thread = ({
  live,
  header,
  density = 'full',
}: {
  readonly live: LiveSession
  readonly header?: ReactNode
  readonly density?: ThreadDensity
}) => {
  const services = useServices()
  const { t } = services
  const tab = useChatTab()
  const { profile } = tab
  const pin = usePinState(density)
  const branch = useMemo(
    () => (through: MessageId | null) => {
      void runAction(services, 'desktop.branchFailed', async () => {
        const session = await live.branch(through)
        void services.sessions(profile).load(profile)
        openChatTab(services, { profile, session })
      })
    },
    [live, services, profile],
  )
  const rerun = useMemo<Rerun>(
    () => async (from, text, attachments) => {
      const files = resent(attachments)
      const result = await live.rerun(from, { text, attachments: files })
      if (result === null) return t.t('desktop.sessionBusy')
      if (!('refused' in result)) return null
      // The editor belongs to the old row. After a successful rewind it is gone, so
      // preserve a refused replacement in this pane's composer for another attempt.
      if (result.rewound && tab.route.kind === 'session' && tab.route.session === live.id)
        tab.buffer.restore(insertText(emptyDraft, 0, text), files)
      return result.refused
    },
    [live, tab, t],
  )
  // What the thread draws: the transcript, redrawn at main's streaming pace while a reply streams.
  const drawn = useMemo(() => streamFlushed(live.transcript), [live])
  useLayoutEffect(() => drawn.drawn())
  const rowsStore = useMemo(() => derive(drawn, thread), [drawn])
  const statusStore = useMemo(() => derive(drawn, shownStatus), [drawn])
  const rows = useStore(rowsStore)
  const status = useStore(statusStore)
  const questions = useStore(drawn, openPrompts)
  const timed = useStore(drawn, held => held.turnOf)
  const blocks = useMemo(() => project(rows, status, timed), [rows, status, timed])
  // The turns, kept from the last projection where unchanged (React's "state from the previous render").
  const [shared, setShared] = useState(() => ({ blocks, turns: turnsOf(blocks) }))
  if (shared.blocks !== blocks) setShared({ blocks, turns: shareTurns(shared.turns, turnsOf(blocks)) })
  const { turns } = shared
  const timings = useTimings(live, rows)
  const { toasts } = services
  const stop = useCallback((): void => stopTurn(live, toasts, t), [live, toasts, t])
  // Follows the end while the reader is there, lets go when they scroll up, takes hold again at the
  // bottom; snap, never spring (main's library and settings). The windowed list only keeps the
  // reader's place when an older page lands above and when a turn above the viewport is measured.
  const scroll = useStickToBottom({ initial: 'instant', resize: 'instant' })
  const bridge = useMemo(threadBridge, [])
  // The scroller as state as well as the library's ref: the windowed list inside it needs the
  // element, and its effects run before this ref is attached.
  const [scroller, setScroller] = useState<HTMLDivElement | null>(null)
  const { scrollRef: follow } = scroll
  const scrollRef = useCallback(
    (element: HTMLDivElement | null) => {
      follow(element)
      setScroller(element)
    },
    [follow],
  )
  const history = useHistoryNavigation(live, scroll, bridge)
  // History pages are cut by message count, so the oldest page read may begin inside a turn. That
  // part shows with its prompt once the page before it is read: the thread starts at a whole turn,
  // and the turn being read keeps its identity when the page lands above (the list anchors on it).
  // A page holding no prompt at all still shows.
  const more = history.showEarlier !== null
  // (A search hit inside that part shows it at once: the jump matters more than the anchor.)
  const target = history.target
  const shown = useMemo(() => {
    const first = turns[0]
    const partial = more && turns.length > 1 && first !== undefined && first.blocks[0]?.kind !== 'prompt'
    return partial && (target === null || !turnHolds(first, target)) ? turns.slice(1) : turns
  }, [turns, more, target])
  const disclosures = useMemo(() => new Map<string, boolean>(), [live])
  const editAsk = useMemo(() => createStore<string | null>(null), [live])
  const { stopScroll } = scroll
  useReaderTakeover(scroller, stopScroll)
  useThreadPaging(tab.page, scroller, stopScroll, history.page)
  const inPage = useCallback(
    (element: HTMLElement) => {
      stopScroll()
      element.scrollIntoView({ block: 'center' })
    },
    [stopScroll],
  )
  const hidden = useStore(services.prefs, p => p['hermes.desktop.hideThreadTimeline'] === 'true')
  const last = blocks.at(-1)
  const awaiting = status.running && (last === undefined || last.kind === 'prompt')
  const promptBlocks = useMemo(() => blocks.filter((b): b is PromptBlock => b.kind === 'prompt'), [blocks])
  const asked = useMemo(
    () => new Set(questions.flatMap(q => (q.call === null ? [] : [q.call as string]))),
    [questions],
  )
  return (
    <div
      className="thread"
      data-density={density}
      data-pinned={pin?.pinned ?? true}
      data-running={status.running}
    >
      <div className="thread-scroll" ref={scrollRef} onWheel={event => history.wheel(event.deltaY)}>
        {header}
        <div className="thread-body" ref={scroll.contentRef}>
          {history.button}
          <BranchFrom value={branch}>
            <RerunContext value={rerun}>
              <EditAsk value={editAsk}>
                <ThreadSession value={live}>
                  <ThreadGallery live={live}>
                    <AskedCalls value={asked}>
                      <Disclosures value={disclosures}>
                        <InPageScroll value={inPage}>
                          <TurnList
                            bridge={bridge}
                            onStop={stop}
                            pin={pin}
                            scroller={scroller}
                            target={history.target}
                            timings={timings}
                            turns={shown}
                          />
                        </InPageScroll>
                      </Disclosures>
                    </AskedCalls>
                  </ThreadGallery>
                </ThreadSession>
              </EditAsk>
            </RerunContext>
          </BranchFrom>
          {awaiting && (
            <div className="response" data-live>
              <div className="response-body">
                <Loading since={status.startedAt === null ? null : status.startedAt * 1000} />
              </div>
            </div>
          )}
          <section aria-label={t.t('notifications.native.approvalTitle')} className="thread-approvals">
            {questions.map((question: Prompt) => (
              <PromptCard key={question.id} live={live} prompt={question} />
            ))}
            <CommandQuestionCard live={live} />
          </section>
          <div className="thread-tail" />
        </div>
      </div>
      {density === 'full' && !hidden && (promptBlocks.length > 0 || history.showEarlier !== null) && (
        <Timeline scroll={scroll} prompts={promptBlocks} history={history} thread={bridge} />
      )}
      <JumpToBottom scroll={scroll} history={history} />
    </div>
  )
}

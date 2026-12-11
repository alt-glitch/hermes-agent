/**
 * One conversation as main's portal and classic shells draw it: the agent's label, each prompt
 * and its response (live rows while the turn runs, folded work and the answer once it settles),
 * the questions waiting on the user (approval, clarify) and the timeline beside the thread.
 * Everything drawn comes from the session's transcript through `project`.
 */

import type { MessageId, Prompt } from '@hermes/wire'
import { IconCopy, IconGitFork, IconRefresh, IconWaveSine } from '@tabler/icons-react'
import {
  createContext,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react'
import { useVirtualizer } from '@tanstack/react-virtual'
import { useStickToBottom } from 'use-stick-to-bottom'

import { useServices } from '../app/services'
import { createStore, derive, type ReadStore, type Store } from '../core/store'
import { useStore } from '../core/react'
import type { LiveSession } from '../session/live'
import type { Row } from '../transcript/types'
import { prompts as openPrompts, shownStatus, thread } from '../transcript/view'
import { cn } from '../ui/cn'
import { Codicon } from '../ui/icon'
import { clockTime } from '../ui/time'
import { PromptCard } from './prompt-card'
import { PromptRow, RerunContext, resent, type PinState, type Rerun } from './prompt-row'
import { project, workDuration, type Block, type Item, type PromptBlock, type ResponseBlock } from './project'
import { toolTitle } from './tool-title'
import { ReviewNote, reviewOf } from './review-note'
import './thread.css'
import { AgentOrb } from '../ui/agent-orb'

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
  const { t } = useServices()
  const [open, setOpen] = useState(false)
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
  const title = toolTitle(t, tool.name, tool.arguments, !running)
  const [open, setOpen] = useState(false)
  const [dismissed, setDismissed] = useState(false)
  if (dismissed) return null
  if (running)
    return (
      <div className="work-line work-tool" data-status="running">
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
    <div className="work-line work-tool" data-status={tool.status}>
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
        <div className="response-text">
          <ReplyMarkdown live={live} text={item.text} />
        </div>
      )
  }
}

/** A reply's text as Markdown once the renderer's chunk is in; as written until then. */
const ReplyMarkdown = ({ text, live }: { readonly text: string; readonly live: boolean }) => {
  const loaded = useStore(useServices().markdown.state)
  if (loaded === null) return <div className="response-plain">{text}</div>
  const { Markdown } = loaded
  return <Markdown kit={loaded.kit} live={live} text={text} />
}

/** Main's classic glyphs for the footer's codicons (tabler's, through main's `lib/icons.ts`). */
const CLASSIC_GLYPHS = {
  'git-branch': IconGitFork,
  copy: IconCopy,
  unmute: IconWaveSine,
  refresh: IconRefresh,
} as const

const ClassicGlyph = ({ icon }: { readonly icon: keyof typeof CLASSIC_GLYPHS }) => {
  const Glyph = CLASSIC_GLYPHS[icon]
  return <Glyph className="response-action-glyph" size={14} />
}

/** One footer button; the classic shell's icons are images to assistive tech (unnamed), as main's are. */
const action = (
  shell: 'portal' | 'classic',
  label: string,
  icon: keyof typeof CLASSIC_GLYPHS,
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
    {shell === 'classic' ? <ClassicGlyph icon={icon} /> : <Codicon name={icon} />}
  </button>
)

const Footer = ({ block, live }: { readonly block: ResponseBlock; readonly live: boolean }) => {
  const { t, clock, bridge, look } = useServices()
  const shell = useStore(look, current => current.shell)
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
        {!block.stopped && (
          <div className="response-actions">
            <div className="response-actions-row">
              <time className="response-time">
                {clockTime(block.at ?? Math.floor(clock() / 1000), clock())}
              </time>
              {action(
                shell,
                t.t('assistant.thread.branchNewChat'),
                'git-branch',
                () => branch(block.through),
                live,
              )}
              {action(
                shell,
                t.t('assistant.thread.copy'),
                'copy',
                () => bridge.send('clipboard.writeText', { text: block.copy }),
                false,
              )}
              {/* Waiting on `voice.speak` (tools lead): the backend answers `unsupported`. */}
              {action(shell, t.t('assistant.thread.readAloud'), 'unmute', null, true)}
              {action(
                shell,
                t.t('assistant.thread.refresh'),
                'refresh',
                () => {
                  if (prompt !== null && from !== null) rerun(from, prompt.text, prompt.attachments)
                },
                live || from === null,
              )}
            </div>
          </div>
        )}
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

const ResponseView = ({ block, timings }: { readonly block: ResponseBlock; readonly timings: Timings }) => {
  const { t } = useServices()
  const [open, setOpen] = useState(false)
  const fold = block.fold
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
  const { kv, t } = useServices()
  const [pinned, setPinned] = useState(() => kv.get(PROMPT_PIN_KEY) !== 'false')
  return t.shell === 'portal' && (density === 'compact' || !pinned)
    ? {
        pinned,
        toggle: () => {
          kv.set(PROMPT_PIN_KEY, String(!pinned))
          setPinned(!pinned)
        },
      }
    : null
}

const BlockView = ({
  block,
  timings,
  onStop,
  pin,
}: {
  readonly block: Block
  readonly timings: Timings
  readonly onStop: () => void
  readonly pin: PinState | null
}) => {
  const { t } = useServices()
  switch (block.kind) {
    case 'prompt':
      return <PromptRow block={block} onStop={onStop} pin={pin} />
    case 'response':
      return <ResponseView block={block} timings={timings} />
    case 'turn-end':
      return <TurnEndView error={block.error} outcome={block.outcome} />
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

export const AgentChip = ({ name, profile }: { readonly name: string; readonly profile: string }) => (
  <div className="thread-agent">
    <button className="thread-agent-chip" type="button">
      <AgentOrb className="thread-agent-avatar" profile={profile} />
      <span className="thread-agent-name">{name}</span>
    </button>
  </div>
)

/** A block's height before it is measured (a prompt is ~45 px, a reply a few hundred). */
const ESTIMATED_BLOCK_PX = 160
/** Blocks mounted beyond each edge of the viewport: a short chat is mounted whole. */
const OVERSCAN_BLOCKS = 8

/**
 * The full thread's blocks, only those near the viewport mounted (`@tanstack/react-virtual`, main's
 * virtualizer; the transcript benchmark in `plans/desktop.md` chose it over main's windowed tail and
 * t3code's recycled list). Rows stay in the normal flow between two spacers, so the scroll owner
 * (`use-stick-to-bottom`) sees one growing content box and keeps following the end. The compact
 * thread (the HUD) is short and pins prompts with `position: sticky`; it mounts every block.
 */
const VirtualBlocks = ({
  blocks,
  scroller,
  timings,
  onStop,
  pin,
  below,
}: {
  readonly blocks: readonly Block[]
  readonly scroller: () => HTMLElement | null
  readonly timings: Timings
  readonly onStop: () => void
  readonly pin: PinState | null
  /** Where the list writes how many messages lie below the viewport (the scroll pill's count). */
  readonly below: Store<number>
}) => {
  const [list, setList] = useState<HTMLDivElement | null>(null)
  // Where the list starts inside the scroller (the thread's header sits above it), re-read after
  // every render: the header can grow.
  const [margin, setMargin] = useState(0)
  useLayoutEffect(() => {
    const element = scroller()
    if (list === null || element === null) return
    const next = list.getBoundingClientRect().top - element.getBoundingClientRect().top + element.scrollTop
    if (Math.abs(next - margin) > 0.5) setMargin(next)
  })
  const virtualizer = useVirtualizer({
    count: blocks.length,
    getScrollElement: scroller,
    estimateSize: () => ESTIMATED_BLOCK_PX,
    overscan: OVERSCAN_BLOCKS,
    getItemKey: index => blocks[index]?.key ?? index,
    scrollMargin: margin,
  })
  const items = virtualizer.getVirtualItems()
  const viewportEnd = (virtualizer.scrollOffset ?? 0) + (virtualizer.scrollRect?.height ?? 0)
  const messagesBelow = virtualizer.measurementsCache.filter(item => {
    const kind = blocks[item.index]?.kind
    // A message not yet read to its end counts (main's: a long reply below the fold is "1 message").
    return item.end > viewportEnd + 1 && (kind === 'prompt' || kind === 'response')
  }).length
  useLayoutEffect(() => below.set(messagesBelow))
  const before = (items[0]?.start ?? margin) - margin
  const after = virtualizer.getTotalSize() - ((items.at(-1)?.end ?? margin) - margin)
  return (
    <div className="thread-blocks" ref={setList} style={{ paddingTop: before, paddingBottom: after }}>
      {items.map(item => {
        const block = blocks[item.index]
        if (block === undefined) return null
        return (
          <div
            className="thread-block"
            data-index={item.index}
            key={item.key}
            ref={virtualizer.measureElement}
          >
            <BlockView block={block} onStop={onStop} pin={pin} timings={timings} />
          </div>
        )
      })}
    </div>
  )
}

/**
 * Main's jump control (`app/chat/scroll-to-bottom-button.tsx`): shown while the reader is away from
 * the end, centred above the composer, with how many messages lie below; while a question waits it
 * says so and jumps to it instead. Hidden from assistive tech while not shown, as main's.
 */
const ScrollPill = ({
  atBottom,
  below,
  approval,
  onJump,
}: {
  readonly atBottom: boolean
  readonly below: ReadStore<number>
  readonly approval: boolean
  readonly onJump: () => void
}) => {
  const { t } = useServices()
  const count = useStore(below)
  const visible = !atBottom
  const shown = useRef(false)
  if (visible) shown.current = true
  const state = visible ? 'in' : shown.current ? 'out' : 'idle'
  const counted = count > 0 ? t.t('sidebar.messageCount', { count }) : ''
  const label = approval
    ? t.t('assistant.approval.jumpToApproval')
    : counted === ''
      ? t.t('assistant.thread.scrollToBottom')
      : `${t.t('assistant.thread.scrollToBottom')} · ${counted}`
  return (
    <button
      aria-hidden={!visible}
      aria-label={label}
      className={cn(
        'thread-jump-button absolute bottom-4 left-1/2 z-20 flex h-8 items-center gap-1.5 rounded-full border bg-(--composer-fill) px-3 text-xs font-medium',
        visible && 'backdrop-blur-[0.75rem]',
        approval
          ? 'border-primary/40 text-primary hover:bg-primary/10'
          : 'border-border/65 text-muted-foreground hover:text-foreground',
        !visible && 'pointer-events-none',
      )}
      data-state={state}
      onClick={onJump}
      tabIndex={visible ? 0 : -1}
      type="button"
    >
      <Codicon name="arrow-down" size="0.875rem" />
      <span aria-hidden className="whitespace-nowrap tabular-nums">
        {approval || count <= 0 ? label : counted}
      </span>
    </button>
  )
}

export const Thread = ({
  live,
  header,
  density = 'full',
}: {
  readonly live: LiveSession
  readonly header?: ReactNode
  readonly density?: ThreadDensity
}) => {
  const { t, route, navigate } = useServices()
  const pin = usePinState(density)
  const branch = useMemo(
    () => (through: MessageId | null) => {
      const here = route.get()
      const owner = here.kind === 'session' ? here.owner : null
      void live
        .branch(through)
        .then(session => navigate({ kind: 'session', session, owner }))
        .catch(() => undefined)
    },
    [live, navigate, route],
  )
  const rerun = useMemo<Rerun>(
    () => (from, text, attachments) =>
      void live.rerun(from, { text, attachments: resent(attachments) }).catch(() => undefined),
    [live],
  )
  const rowsStore = useMemo(() => derive(live.transcript, thread), [live])
  const statusStore = useMemo(() => derive(live.transcript, shownStatus), [live])
  const rows = useStore(rowsStore)
  const status = useStore(statusStore)
  const questions = useStore(live.transcript, openPrompts)
  const timed = useStore(live.transcript, held => held.turnOf)
  const blocks = useMemo(() => project(rows, status, timed), [rows, status, timed])
  const timings = useTimings(live, rows)
  const stop = (): void => void live.interrupt().catch(() => undefined)
  // The one writer of the scroll position (main's library and settings): follow the end while the reader
  // is there, let go when they scroll up, take hold again at the bottom; snap, never spring.
  const { scrollRef, contentRef, isAtBottom, scrollToBottom } = useStickToBottom({
    initial: 'instant',
    resize: 'instant',
  })
  const below = useMemo(() => createStore(0), [])
  const last = blocks.at(-1)
  const awaiting = status.running && (last === undefined || last.kind === 'prompt')
  const promptBlocks = blocks.filter((b): b is PromptBlock => b.kind === 'prompt')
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
      <div className="thread-scroll" ref={scrollRef}>
        {header}
        <div className="thread-body" ref={contentRef}>
          <BranchFrom value={branch}>
            <RerunContext value={rerun}>
              <AskedCalls value={asked}>
                {density === 'full' ? (
                  <VirtualBlocks
                    blocks={blocks}
                    onStop={stop}
                    pin={pin}
                    below={below}
                    scroller={() => scrollRef.current}
                    timings={timings}
                  />
                ) : (
                  blocks.map(block => (
                    <BlockView block={block} key={block.key} onStop={stop} pin={pin} timings={timings} />
                  ))
                )}
              </AskedCalls>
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
          </section>
          <div className="thread-tail" />
        </div>
      </div>
      {density === 'full' && (
        <nav aria-label="Conversation timeline" className="thread-timeline">
          <div>
            <div>
              {promptBlocks.map(block => (
                <button aria-label={block.text} className="timeline-tick" key={block.key} type="button">
                  <span />
                </button>
              ))}
            </div>
          </div>
        </nav>
      )}
      {density === 'full' && (
        <ScrollPill
          approval={questions.length > 0}
          atBottom={isAtBottom}
          below={below}
          onJump={() => {
            const approvals = scrollRef.current?.querySelector('.thread-approvals')
            if (questions.length > 0 && approvals) approvals.scrollIntoView({ block: 'nearest' })
            else void scrollToBottom('instant')
          }}
        />
      )}
    </div>
  )
}

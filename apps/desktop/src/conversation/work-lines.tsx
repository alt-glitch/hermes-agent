/**
 * The lines of an answer's work (main's assistant-ui scaffold rows): a reasoning line, a tool call's line
 * with its output (a page's preview of a long one, and Show all), the ticker a live step runs.
 */

import { useContext, useEffect, useState, type ReactNode } from 'react'

import { useChatTab } from '../app/chat-profile'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { useConfigValue } from '../settings/fields'
import { REASONING_KEY } from '../settings/presentation'
import type { ToolView } from '../transcript/types'
import { Button } from '../ui/button'
import { Codicon } from '../ui/icon'
import { useDisclosure } from './disclosure'
import type { Item } from './project'
import { ThreadSession } from './thread-session'
import { toolLineTitle } from './tool-title'

/** When this window saw each tool call start and finish (the wire carries no tool timings). */
export interface Timings {
  readonly started: ReadonlyMap<string, number>
  readonly finished: ReadonlyMap<string, number>
}

/** Seconds since `from` (ms), ticking once a second while shown. */
export const useElapsed = (from: number | null): number => {
  const { clock } = useServices()
  const [now, setNow] = useState(() => clock())
  useEffect(() => {
    if (from === null) return
    const timer = setInterval(() => setNow(clock()), 1000)
    return () => clearInterval(timer)
  }, [from, clock])
  return from === null ? 0 : Math.max(0, Math.floor((now - from) / 1000))
}

export const ScaffoldLine = ({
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

export const ReasoningLine = ({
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

export const ToolLine = ({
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
      {open && tool.cut !== null && <ToolOutputPreviewBar cut={tool.cut} />}
    </div>
  )
}

/** A size for the preview bar as main writes it (`48.9 KB`, `1.2 MB`; tool-output-expansion.ts). */
export const outputSize = (bytes: number): string | null => {
  if (!Number.isFinite(bytes) || bytes <= 0) return null
  if (bytes < 1024) return `${Math.round(bytes)} B`
  const kb = bytes / 1024
  if (kb < 1024) return `${kb >= 100 ? Math.round(kb) : kb.toFixed(1)} KB`
  const mb = kb / 1024
  return `${mb >= 100 ? Math.round(mb) : mb.toFixed(1)} MB`
}

/**
 * Under a tool output a page sent as a preview: how long it is whole and Show all, which reads the row
 * whole from the chat's own server (main's ToolOutputPreviewBar; the row then replaces its preview, so a
 * later page's preview never takes it back). A failed read says so and offers Try again.
 */
const ToolOutputPreviewBar = ({ cut }: { readonly cut: NonNullable<ToolView['cut']> }) => {
  const { t } = useServices()
  const live = useContext(ThreadSession)
  const [state, setState] = useState<'idle' | 'loading' | 'failed'>('idle')
  const size = outputSize(cut.bytes)
  const failed = state === 'failed'
  const summary = failed
    ? t.t('assistant.tool.loadFullOutputFailed')
    : size === null
      ? t.t('assistant.tool.previewSummaryUnknown')
      : t.t('assistant.tool.previewSummary', { size })
  const showAll = () => {
    if (live === null) return
    setState('loading')
    live.readWhole(cut.message).then(
      () => setState('idle'),
      () => setState('failed'),
    )
  }
  return (
    <div className="work-tool-preview-bar" data-slot="tool-output-preview-bar">
      <span className="work-tool-preview-summary" data-failed={failed}>
        {summary}
      </span>
      {live !== null && (
        <Button
          disabled={state === 'loading'}
          onClick={event => {
            event.stopPropagation()
            showAll()
          }}
          size="xs"
          type="button"
          variant="ghost"
        >
          {state === 'loading'
            ? t.t('assistant.tool.loadingFullOutput')
            : failed
              ? t.t('assistant.tool.retryLoadFullOutput')
              : t.t('assistant.tool.showAllOutput')}
        </Button>
      )}
    </div>
  )
}

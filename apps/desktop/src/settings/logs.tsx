/** The same log picker and controls for Command Center and Settings › System. */

import { IconArrowBarToDown, IconArrowBarToUp, IconCopy, IconRefresh, IconSearch } from '@tabler/icons-react'
import { useEffect, useRef, useState } from 'react'

import { useStore } from '../core/react'
import { useServices } from '../app/services'

const LOG_FILES = ['agent', 'errors', 'gateway', 'desktop'] as const
const LOG_LEVELS = ['all', 'info', 'warning', 'error'] as const

const Tabs = <T extends string>({
  values,
  value,
  onChange,
}: {
  readonly values: readonly T[]
  readonly value: T
  readonly onChange: (next: T) => void
}) => (
  <div className="cc-tabs">
    {values.map(item => (
      <button
        className="cc-tab"
        aria-pressed={item === value}
        data-active={item === value}
        key={item}
        onClick={() => onChange(item)}
        type="button"
      >
        {item}
      </button>
    ))}
  </div>
)

export const Logs = () => {
  const { backends, t, bridge } = useServices()
  const online = useStore(backends.connected)
  const [file, setFile] = useState<(typeof LOG_FILES)[number]>('agent')
  const [level, setLevel] = useState<(typeof LOG_LEVELS)[number]>('all')
  const [query, setQuery] = useState('')
  const [lines, setLines] = useState<string | null>(null)
  const [failure, setFailure] = useState<string | null>(null)
  const [refresh, setRefresh] = useState(0)
  const content = useRef<HTMLPreElement>(null)
  useEffect(() => {
    if (!online) {
      setLines(null)
      setFailure(null)
      return
    }
    let active = true
    const timer = setTimeout(
      () => {
        void backends
          .client()
          .then(client => client.call('logs.read', { file, level, lines: 500, search: query }))
          .then(
            result => {
              if (!active) return
              setFailure(null)
              return setLines(result.lines.join('\n'))
            },
            error => {
              if (!active) return
              setFailure(String(error))
              return setLines(null)
            },
          )
      },
      query ? 175 : 0,
    )
    return () => {
      active = false
      clearTimeout(timer)
    }
  }, [file, level, query, backends, refresh, online])
  useEffect(() => {
    if (content.current) content.current.scrollTop = content.current.scrollHeight
  }, [lines])
  return (
    <div className="cc-logs">
      <div className="cc-logs-head">
        <span className="cc-label">{t.t('commandCenter.recentLogs')}</span>
        <div className="cc-logs-tools">
          <Tabs onChange={setFile} value={file} values={LOG_FILES} />
          <Tabs onChange={setLevel} value={level} values={LOG_LEVELS} />
          <label className="cc-search">
            <IconSearch size={14} />
            <input
              aria-label={t.t('commandCenter.logSearchPlaceholder')}
              onChange={event => setQuery(event.target.value)}
              placeholder={t.t('commandCenter.logSearchPlaceholder')}
              type="text"
              value={query}
            />
          </label>
        </div>
      </div>
      <div className="cc-log">
        <div className="cc-log-tools">
          <button
            aria-label="Top of log"
            onClick={() => content.current?.scrollTo(0, 0)}
            className="cc-icon"
            type="button"
          >
            <IconArrowBarToUp size={14} />
          </button>
          <button
            aria-label="Bottom of log"
            onClick={() => content.current?.scrollTo(0, content.current.scrollHeight)}
            className="cc-icon"
            type="button"
          >
            <IconArrowBarToDown size={14} />
          </button>
          <button
            aria-label={t.t('common.refresh')}
            className="cc-icon"
            onClick={() => setRefresh(value => value + 1)}
            type="button"
          >
            <IconRefresh size={14} />
          </button>
          <button
            aria-label={t.t('common.copy')}
            disabled={!lines}
            onClick={() => bridge.send('clipboard.writeText', { text: lines ?? '' })}
            className="cc-icon"
            type="button"
          >
            <IconCopy size={14} />
          </button>
        </div>
        {failure !== null ? (
          <p className="cc-log-empty" role="alert">
            {failure}
          </p>
        ) : lines ? (
          <pre className="cc-log-lines" ref={content}>
            {lines}
          </pre>
        ) : (
          <p className="cc-log-empty">{t.t(lines === null ? 'common.loading' : 'commandCenter.noLogs')}</p>
        )}
      </div>
    </div>
  )
}

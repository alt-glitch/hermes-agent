import { FitAddon } from '@xterm/addon-fit'
import { Unicode11Addon } from '@xterm/addon-unicode11'
import { Terminal } from '@xterm/xterm'
import { useEffect, useRef, useState } from 'react'
import { readLines, type TerminalTab } from './terminals'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import '@xterm/xterm/css/xterm.css'

const colors = (dark: boolean) =>
  dark
    ? { background: '#1c1c1e', foreground: '#ededed', cursor: '#ededed' }
    : { background: '#fafafa', foreground: '#202124', cursor: '#202124' }

type Status = { kind: 'starting' } | { kind: 'live'; id: string } | { kind: 'stopped'; reason: string }

export const TerminalView = ({ tab, visible }: { readonly tab: TerminalTab; readonly visible: boolean }) => {
  const { bridge, t, look } = useServices()
  const dark = useStore(look, value => value.theme === 'dark')
  const host = useRef<HTMLDivElement>(null)
  const terminal = useRef<Terminal | null>(null)
  const [status, setStatus] = useState<Status>({ kind: 'starting' })
  const [attempt, restart] = useState(0)
  useEffect(() => {
    const element = host.current
    if (!element) return undefined
    const term = new Terminal({
      allowProposedApi: true, // Unicode11Addon requires the xterm unicode API.
      fontFamily: '"JetBrains Mono", monospace',
      fontSize: 13,
      scrollback: 5000,
      theme: colors(look.get().theme === 'dark'),
    })
    terminal.current = term
    tab.read = (start, count) => {
      const buffer = term.buffer.active
      return readLines(
        buffer.length,
        term.rows,
        buffer.baseY,
        buffer.baseY + buffer.cursorY,
        index => buffer.getLine(index)?.translateToString(true) ?? '',
        start,
        count,
      )
    }
    const fit = new FitAddon()
    term.loadAddon(fit)
    term.loadAddon(new Unicode11Addon())
    term.unicode.activeVersion = '11'
    term.open(element)
    const resize = () => {
      if (!element.clientWidth || !element.clientHeight) return
      const dimensions = fit.proposeDimensions()
      if (dimensions)
        term.resize(Math.max(2, Math.min(1000, dimensions.cols)), Math.max(2, Math.min(500, dimensions.rows)))
    }
    resize()
    const observer = new ResizeObserver(resize)
    observer.observe(element)
    return () => {
      observer.disconnect()
      delete tab.read
      terminal.current = null
      term.dispose()
    }
  }, [look, tab])
  useEffect(() => {
    const term = terminal.current
    if (!term) return undefined
    let closed = false
    let id: string | null = null
    const output = bridge.on('terminal.output', e => {
      if (e.id === id) term.write(e.data)
    })
    const exited = bridge.on('terminal.exited', e => {
      if (e.id !== id) return
      id = null
      setStatus({ kind: 'stopped', reason: '' })
    })
    const resize = term.onResize(({ cols, rows }) => {
      if (id) bridge.send('terminal.resize', { id, cols, rows })
    })
    const input = term.onData(data => {
      if (!id) return
      // Discrete send frames preserve order. Never cut a UTF-16 pair between frames.
      let offset = 0
      while (offset < data.length) {
        let end = Math.min(offset + 65536, data.length)
        if (end < data.length && data.charCodeAt(end - 1) >= 0xd800 && data.charCodeAt(end - 1) <= 0xdbff)
          end--
        bridge.send('terminal.write', { id, data: data.slice(offset, end) })
        offset = end
      }
    })
    const start = async () => {
      const result = await bridge.invoke('terminal.start', {
        cols: term.cols,
        rows: term.rows,
        ...(tab.cwd ? { cwd: tab.cwd } : {}),
      })
      if (!result.ok) {
        if (!closed) setStatus({ kind: 'stopped', reason: result.reason })
        return
      }
      if (closed) return bridge.send('terminal.dispose', { id: result.id })
      id = result.id
      bridge.send('terminal.attach', { id })
      bridge.send('terminal.resize', { id, cols: term.cols, rows: term.rows })
      setStatus({ kind: 'live', id })
    }
    void start().catch((error: unknown) => {
      if (!closed)
        setStatus({ kind: 'stopped', reason: error instanceof Error ? error.message : String(error) })
    })
    return () => {
      closed = true
      output()
      exited()
      input.dispose()
      resize.dispose()
      if (id) bridge.send('terminal.dispose', { id })
    }
  }, [bridge, tab, attempt])
  useEffect(() => {
    if (terminal.current) terminal.current.options.theme = colors(dark)
  }, [dark])
  useEffect(() => {
    if (visible && status.kind === 'live') terminal.current?.focus()
  }, [visible, status])
  return (
    <div className="workspace-console" hidden={!visible}>
      <div ref={host} className="workspace-xterm" data-terminal-status={status.kind} />
      {status.kind === 'stopped' && (
        <button
          type="button"
          className="workspace-restart"
          onClick={() => {
            setStatus({ kind: 'starting' })
            restart(n => n + 1)
          }}
        >
          {status.reason || t.t('rightSidebar.terminalDisconnectedBody')} · {t.t('rightSidebar.tryAgain')}
        </button>
      )}
    </div>
  )
}

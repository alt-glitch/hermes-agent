import { FitAddon } from '@xterm/addon-fit'
import { SerializeAddon } from '@xterm/addon-serialize'
import { Unicode11Addon } from '@xterm/addon-unicode11'
import { WebLinksAddon } from '@xterm/addon-web-links'
import { WebglAddon } from '@xterm/addon-webgl'
import { Terminal } from '@xterm/xterm'
import { isProfileId } from '@hermes/desktop-ipc'
import { ContextMenu } from 'radix-ui'
import { focusWithSelection } from './selection'
import { FILE_DRAG } from './file-refs'
import { terminalDrop } from './terminal-drop'
import { terminalIntent, terminalLink, type TerminalIntent } from './terminal-input'
import { useEffect, useRef, useState } from 'react'
import { readLines, type TerminalTab } from './terminals'
import { bootGapFilter, REVIVE_SCROLLBACK, snapshotPersister } from './terminal-revive'
import { useServices, type Look } from '../app/services'
import { openLink } from '../app/open-link'
import { useConfigValue } from '../settings/fields'
import { useStore } from '../core/react'
import '@xterm/xterm/css/xterm.css'

const defaultFont = '"JetBrains Mono", "Cascadia Code", "SF Mono", Menlo, Consolas, monospace'
const terminalFont = (value: unknown) => {
  const configured = typeof value === 'string' ? value.trim() : ''
  // Xterm writes this value into a stylesheet. Accept one valid family or
  // stack and keep the bundled mono face available for missing glyphs.
  if (!configured || /[;{}]/.test(configured)) return defaultFont
  const stack = configured + ', ' + defaultFont
  return CSS.supports('font-family', stack) ? stack : defaultFont
}

const colors = ({ theme, palette, terminal }: Look) => {
  const dark = theme === 'dark'
  const foreground = palette?.[1] ?? (dark ? '#ededed' : '#202124')
  return {
    background: palette?.[0] ?? (dark ? '#1c1c1e' : '#fafafa'),
    foreground,
    cursor: foreground,
    ...terminal,
  }
}

type Status = { kind: 'starting' } | { kind: 'live'; id: string } | { kind: 'stopped'; reason: string }

export const TerminalView = ({ tab, visible }: { readonly tab: TerminalTab; readonly visible: boolean }) => {
  const { bridge, t, look, translator, toasts, route, workspace, settings, backends, clock } = useServices()
  const local = backends.connection === 'local'
  const ssh = backends.terminal?.ssh === true
  const family = terminalFont(useConfigValue('terminal.font_family', tab.profile).value)
  useEffect(() => settings.open(tab.profile), [settings, tab.profile])
  const refit = useRef<() => void>(() => undefined)
  const appearance = useStore(look)
  const host = useRef<HTMLDivElement>(null)
  const terminal = useRef<Terminal | null>(null)
  const [status, setStatus] = useState<Status>({ kind: 'starting' })
  const [attempt, restart] = useState(0)
  const [selected, setSelected] = useState(false)
  const afterMenu = useRef<TerminalIntent | null>(null)
  const act = useRef<(intent: TerminalIntent) => void>(() => undefined)
  // Relaunch restore (main's revive buffer): the history this tab showed last time, read once per
  // mount; whether the user put anything into the shell since (keys, typing, paste, drop: never
  // xterm's own replies to a shell's queries); and what serializes the screens to save.
  const loaded = useRef(tab.process ? '' : tab.revive.get())
  const touchedByUser = useRef(false)
  const replaying = useRef(false)
  const serializer = useRef<SerializeAddon | null>(null)
  useEffect(() => {
    const element = host.current
    if (!element) return undefined
    const activate = (event: MouseEvent, href: string) => {
      const link = terminalLink(event, href, bridge.boot.platform)
      if (!link || !element.getClientRects().length) return
      const active = workspace.tabs.active.get()
      if (workspace.terminals.state.get().current !== tab || active.profile !== tab.profile) return
      if (link.external) openLink({ bridge, toasts, t }, link.url)
      else if (local && workspace.browser.preview(active, link.url)) workspace.sidebar.set('browser')
    }
    const term = new Terminal({
      allowProposedApi: true, // Unicode11Addon requires the xterm unicode API.
      altClickMovesCursor: false,
      linkHandler: { activate },
      fontFamily: defaultFont,
      fontSize: 13,
      scrollback: 5000,
      theme: colors(look.get()),
    })
    terminal.current = term
    tab.focus = () => term.focus()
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
    const serialize = new SerializeAddon()
    term.loadAddon(serialize)
    serializer.current = serialize
    term.loadAddon(new Unicode11Addon())
    term.unicode.activeVersion = '11'
    // URLs xterm's web-links addon finds in the buffer and OSC 8 hyperlinks both go through the
    // same guarded activation (main's right-sidebar/terminal/links.ts).
    term.loadAddon(new WebLinksAddon(activate))
    term.open(element)
    // The GPU renderer as main's terminal loads it; without WebGL xterm keeps its DOM renderer, and a
    // lost context falls back to it with the buffered rows repainted rather than a black viewport.
    try {
      const gpu = new WebglAddon()
      gpu.onContextLoss(() => {
        gpu.dispose()
        refit.current()
        term.refresh(0, term.rows - 1)
      })
      term.loadAddon(gpu)
    } catch {
      // No WebGL here: the DOM renderer draws.
    }
    // Xterm owns a canvas selection. Mirror it for Edit > Copy while this
    // shell has focus, keeping any live selection in the chat intact.
    const mirrorSelection = () => {
      const field = term.textarea
      const range = document.getSelection()
      if (!field || document.activeElement !== field) return
      if (range?.anchorNode && !range.isCollapsed && !element.contains(range.anchorNode)) return
      field.value = term.getSelection()
      if (field.value) field.select()
    }
    const selection = term.onSelectionChange(mirrorSelection)
    // Xterm clears the helper on blur, including when the context menu
    // temporarily owns the keyboard.
    term.textarea?.addEventListener('focus', mirrorSelection)
    const touched = () => {
      if (!replaying.current) touchedByUser.current = true
    }
    for (const kind of ['keydown', 'input', 'compositionend', 'paste'] as const)
      term.textarea?.addEventListener(kind, touched)
    // The saved history goes above the fresh shell; replies the replayed bytes provoke are not input.
    if (loaded.current) {
      replaying.current = true
      term.write(loaded.current)
      term.write('\r\n', () => {
        replaying.current = false
      })
    }
    term.attachCustomKeyEventHandler(event => {
      const intent = terminalIntent(event, term.hasSelection(), bridge.boot.platform)
      if (!intent) return true
      event.preventDefault()
      event.stopPropagation()
      act.current(intent)
      return false
    })
    const resize = () => {
      if (!element.clientWidth || !element.clientHeight) return
      const dimensions = fit.proposeDimensions()
      if (dimensions)
        term.resize(Math.max(2, Math.min(1000, dimensions.cols)), Math.max(2, Math.min(500, dimensions.rows)))
    }
    refit.current = resize
    resize()
    const observer = new ResizeObserver(resize)
    observer.observe(element)
    return () => {
      observer.disconnect()
      refit.current = () => undefined
      selection.dispose()
      term.textarea?.removeEventListener('focus', mirrorSelection)
      for (const kind of ['keydown', 'input', 'compositionend', 'paste'] as const)
        term.textarea?.removeEventListener(kind, touched)
      serializer.current = null
      delete tab.read
      delete tab.focus
      terminal.current = null
      term.dispose()
    }
  }, [look, tab, bridge, workspace, local])
  useEffect(() => {
    const term = terminal.current
    if (!term) return undefined
    let closed = false
    let id: string | null = null
    // Main claimed these chords in before-input-event. Only the currently
    // focused, live shell may consume them as readline control bytes.
    tab.shortcut = command => {
      if (!id || term.textarea !== document.activeElement || !host.current?.getClientRects().length)
        return false
      bridge.send('terminal.write', { id, data: command === 'close-tab' ? '\x17' : '\x12' })
      return true
    }
    act.current = intent => {
      if (intent === 'paste') {
        if (!id) return
        touchedByUser.current = true
        const shell = id
        void bridge
          .invoke('clipboard.readText')
          .then(text => {
            if (closed || id !== shell || !host.current?.getClientRects().length) return
            return term.paste(text)
          })
          .catch((error: unknown) =>
            toasts.show({
              kind: 'error',
              message: error instanceof Error ? error.message : String(error),
            }),
          )
      } else if (intent === 'all') {
        term.focus()
        term.selectAll()
      } else {
        const text = term.getSelection()
        if (!text) return
        if (intent === 'copy') bridge.send('clipboard.writeText', { text })
        else focusWithSelection({ route, workspace }, text, translator.get().t('rightSidebar.terminal'))
      }
    }
    // Probe the owned PTY after output (including a new prompt after cd).
    // A shell can print arbitrary OSC sequences, so don't use the paths it
    // emits to choose the next shell's launch directory.
    let probe: ReturnType<typeof setTimeout> | undefined
    // A fresh shell's first prompt sits right under the replayed history, and the screens are saved
    // on a throttle after output (user shells only; a job monitor shows another program's output).
    const gap = bootGapFilter()
    const snapshots = tab.process
      ? null
      : snapshotPersister({
          loaded: loaded.current,
          active: () => touchedByUser.current,
          serialize: () => serializer.current?.serialize({ scrollback: REVIVE_SCROLLBACK }) ?? '',
          save: text => tab.revive.set(text),
          now: clock,
          later: (run, ms) => {
            const timer = setTimeout(run, ms)
            return () => clearTimeout(timer)
          },
        })
    const output = bridge.on('terminal.output', e => {
      if (e.id !== id) return
      const text = gap(e.data)
      if (text !== null) term.write(text, snapshots?.schedule)
      if (!local || probe !== undefined || bridge.boot.platform === 'win32') return
      const active = id
      probe = setTimeout(
        () => {
          void bridge
            .invoke('terminal.cwd', { id: active })
            .then(cwd => {
              if (!cwd || closed || active !== id || cwd === tab.details.get().cwd) return undefined
              return tab.details.update(value => ({ ...value, cwd }))
            })
            .catch(() => undefined)
            .finally(() => {
              probe = undefined
            })
        },
        bridge.boot.platform === 'darwin' ? 2000 : 200,
      )
    })
    const exited = bridge.on('terminal.exited', e => {
      if (e.id !== id) return
      id = null
      clearTimeout(probe)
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
      const { cwd } = tab.details.get()
      const { profile } = tab
      if (
        !isProfileId(profile) ||
        (!local && !backends.terminal) ||
        (ssh && !backends.attached(profile).get())
      ) {
        setStatus({ kind: 'stopped', reason: '' })
        return
      }
      const result = await bridge.invoke('terminal.start', {
        cols: term.cols,
        rows: term.rows,
        ...(backends.terminal ? { owner: { ...backends.terminal, profile } } : {}),
        ...(cwd && (local || ssh) ? { cwd } : {}),
      })
      if (!result.ok) {
        if (!closed) setStatus({ kind: 'stopped', reason: result.reason })
        return
      }
      if (closed) return bridge.send('terminal.dispose', { id: result.id })
      id = result.id
      tab.details.update(value => ({ ...value, cwd: local ? result.cwd : value.cwd, shell: result.shell }))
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
      clearTimeout(probe)
      delete tab.shortcut
      act.current = () => undefined
      snapshots?.cancel()
      output()
      exited()
      input.dispose()
      resize.dispose()
      if (id) bridge.send('terminal.dispose', { id })
    }
  }, [bridge, tab, attempt, toasts, translator, route, workspace, backends, local, ssh, clock])
  useEffect(() => {
    const term = terminal.current
    if (!term || term.options.fontFamily === family) return
    term.options.fontFamily = family
    const frame = requestAnimationFrame(() => refit.current())
    return () => cancelAnimationFrame(frame)
  }, [family, tab])
  useEffect(() => {
    if (terminal.current) terminal.current.options.theme = colors(appearance)
  }, [appearance])
  useEffect(() => {
    const deck = workspace.terminals.state.get()
    if (visible && status.kind === 'live' && deck.current === tab && deck.focusOnShow)
      terminal.current?.focus()
  }, [visible, status, workspace, tab])
  const reconnect = () => {
    workspace.terminals.select(tab)
    setStatus({ kind: 'starting' })
    restart(n => n + 1)
  }
  return (
    <div
      className="workspace-console"
      hidden={!visible}
      onDragOver={event => {
        if (!event.dataTransfer.types.some(type => type === FILE_DRAG || type === 'Files')) return
        event.preventDefault()
        event.dataTransfer.dropEffect = !ssh && status.kind === 'live' ? 'copy' : 'none'
      }}
      onDrop={event => {
        const transfer = event.dataTransfer
        const internal = transfer.types.includes(FILE_DRAG)
        if (!internal && !transfer.files.length) return
        event.preventDefault()
        event.stopPropagation()
        const term = terminal.current
        if (
          ssh ||
          !visible ||
          !term ||
          status.kind !== 'live' ||
          workspace.terminals.state.get().current !== tab
        )
          return
        const paths = internal
          ? [workspace.fileDrag.takePath(transfer.getData(FILE_DRAG), tab.profile) ?? '']
          : [...transfer.files].map(file => bridge.pathForFile(file))
        const { shell } = tab.details.get()
        const { text, unsafe, unsupported } = terminalDrop(shell, paths)
        if (unsafe.length || unsupported.length)
          toasts.show({
            kind: 'warning',
            title: t.t('rightSidebar.terminalDropControlTitle'),
            message: [
              unsafe.length && t.t('rightSidebar.terminalDropControl', { paths: unsafe.join(', ') }),
              unsupported.length &&
                t.t('rightSidebar.terminalDropUnquotable', { shell, paths: unsupported.join(', ') }),
            ]
              .filter(Boolean)
              .join(' '),
          })
        if (!text) return
        touchedByUser.current = true
        term.paste(text)
        term.focus()
      }}
      onKeyDownCapture={event => {
        if (
          status.kind !== 'stopped' ||
          event.key !== 'Enter' ||
          event.repeat ||
          !host.current?.contains(event.target as Node)
        )
          return
        event.preventDefault()
        event.stopPropagation()
        reconnect()
      }}
    >
      <ContextMenu.Root
        onOpenChange={open => {
          if (open) setSelected(terminal.current?.hasSelection() ?? false)
        }}
      >
        <ContextMenu.Trigger asChild>
          <div ref={host} className="workspace-xterm" data-terminal-status={status.kind} />
        </ContextMenu.Trigger>
        <ContextMenu.Portal>
          <ContextMenu.Content
            className="menu menu-panel"
            onCloseAutoFocus={event => {
              event.preventDefault()
              // A modal menu traps focus until this callback. Selecting
              // while it is open immediately blurs xterm again.
              const action = afterMenu.current
              afterMenu.current = null
              if (action) act.current(action)
              else if (!document.activeElement?.closest('[data-composer-input]')) terminal.current?.focus()
            }}
          >
            <ContextMenu.Item className="menu-item" disabled={!selected} onSelect={() => act.current('copy')}>
              {t.t('common.copy')}
            </ContextMenu.Item>
            <ContextMenu.Item
              className="menu-item"
              disabled={status.kind !== 'live'}
              onSelect={() => act.current('paste')}
            >
              {t.t('contextMenu.edit.paste')}
            </ContextMenu.Item>
            <ContextMenu.Item
              className="menu-item"
              onSelect={() => {
                afterMenu.current = 'all'
              }}
            >
              {t.t('contextMenu.edit.selectAll')}
            </ContextMenu.Item>
            <ContextMenu.Item
              className="menu-item"
              disabled={!selected}
              onSelect={() => {
                afterMenu.current = 'composer'
              }}
            >
              {t.t('keybinds.actions.view.selectionToComposer')}
            </ContextMenu.Item>
          </ContextMenu.Content>
        </ContextMenu.Portal>
      </ContextMenu.Root>
      {status.kind === 'stopped' && (
        <button type="button" className="workspace-restart" onClick={reconnect}>
          {status.reason || t.t('rightSidebar.terminalDisconnectedBody')} · {t.t('rightSidebar.tryAgain')}
        </button>
      )}
    </div>
  )
}

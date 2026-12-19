import type { WebviewTag } from 'electron'
import { browserPartition, loopbackTarget } from '@hermes/desktop-ipc'
import type { Bridge } from '@hermes/desktop-ipc'
import { useEffect, useRef, useState } from 'react'
import { useServices } from '../app/services'
import { UploadSourceLost } from '../composer/uploads'
import { useStore } from '../core/react'
import { Codicon } from '../ui/icon'
import type { ChatTab } from '../panes/tabs'
import { addressOf, popOut, type BrowserPage } from './tabs'
import { asAsked, remember, type Forwards } from './forwards'
import { guestDocument } from './guidance'
import { openGuestMenu } from '../menus/edit-context'
import './browser.css'

const button = (icon: string, title: string, click: () => void, disabled = false) => (
  <button type="button" aria-label={title} title={title} disabled={disabled} onClick={click}>
    <Codicon name={icon} />
  </button>
)

/** `url` as this machine can load it: a remote backend's loopback address through main's forward
 * (remembered in `forwards`, so the address bar and the page's location keep the one asked for). */
const reach = async (
  bridge: Bridge,
  remote: boolean,
  page: BrowserPage,
  forwards: Forwards,
  url: string,
): Promise<string> => {
  if (!remote || loopbackTarget(url) === null) return url
  const target = await bridge.invoke('browser.reach', { url, profile: page.profile }).catch(() => url)
  remember(forwards, url, target)
  return target
}

export const BrowserView = ({
  page,
  visible,
  tab,
}: {
  readonly page: BrowserPage
  readonly visible: boolean
  readonly tab?: ChatTab
}) => {
  const { t, bridge, backends, workspace } = useServices()
  const host = useRef<HTMLDivElement>(null)
  const guest = useRef<WebviewTag | null>(null)
  const navigation = useRef(0)
  const address = useRef<HTMLInputElement>(null)
  const [value, setValue] = useState<string | null>(null)
  const [failed, setFailed] = useState('')
  const [problem, setProblem] = useState('')
  const [consoleOpen, setConsoleOpen] = useState(false)
  const [log, setLog] = useState<readonly string[]>([])
  const [tools, setTools] = useState(false)
  const [ready, setReady] = useState(false)
  const [history, setHistory] = useState({ back: false, forward: false })
  const location = useStore(page.location)
  const popped = useStore(page.popped)
  const mount = !!location.url && !popped
  // Against a remote backend an agent's localhost is the host's: main forwards it over SSH
  // (`browser.reach`); a URL or cloud backend leaves it as it is, and a failure says why.
  const remote = backends.connection !== 'local'
  const forwards = useRef<Forwards>(new Map())
  const reachable = (url: string) => reach(bridge, remote, page, forwards.current, url)
  useEffect(() => {
    if (!mount || !host.current) return
    const view = document.createElement('webview')
    guest.current = view
    view.setAttribute('partition', browserPartition(page.profile))
    const first = page.location.get().url
    const attach = (src: string) => {
      if (guest.current !== view || !host.current) return
      view.setAttribute('src', src)
      host.current.append(view)
    }
    const update = () => {
      if (guest.current !== view) return
      const url = addressOf(asAsked(forwards.current, view.getURL()))
      if (url) page.location.set({ url, title: view.getTitle() })
      setHistory({ back: view.canGoBack(), forward: view.canGoForward() })
    }
    const register = () => {
      if (guest.current !== view) return
      page.document.set(guestDocument(view))
      // A constant read in the guest only. Neither a tool argument nor page content
      // can be interpreted as code in the host renderer.
      page.reader.set(async () => {
        const text: unknown = await view.executeJavaScript('document.body?.innerText ?? ""')
        return typeof text === 'string' ? text : ''
      })
      page.reload.set(() => view.reload())
      setReady(true)
      update()
    }
    view.addEventListener('dom-ready', register)
    view.addEventListener('did-start-navigation', event => {
      if (!event.isMainFrame || guest.current !== view) return
      page.document.set(null)
      page.reader.set(null)
    })
    const navigated = () => {
      if (guest.current === view) navigation.current++
      update()
    }
    view.addEventListener('did-navigate', navigated)
    view.addEventListener('did-navigate-in-page', event => {
      if (event.isMainFrame) {
        navigated()
        register()
      }
    })
    view.addEventListener('page-title-updated', update)
    view.addEventListener('did-finish-load', update)
    view.addEventListener('did-start-loading', () => setFailed(''))
    view.addEventListener('did-fail-load', event => {
      if (event.isMainFrame && event.errorCode !== -3) {
        setFailed(event.errorDescription)
        const url = addressOf(asAsked(forwards.current, event.validatedURL))
        if (url) page.location.set({ url, title: '' })
      }
    })
    view.addEventListener('context-menu', event => openGuestMenu(view, event.params))
    view.addEventListener('devtools-opened', () => setTools(true))
    view.addEventListener('devtools-closed', () => setTools(false))
    view.addEventListener('console-message', event =>
      setLog(current => [...current.slice(-299), event.message]),
    )
    if (remote && loopbackTarget(first) !== null)
      void reach(bridge, remote, page, forwards.current, first).then(attach)
    else attach(first)
    return () => {
      page.document.set(null)
      page.reload.set(null)
      page.reader.set(null)
      guest.current = null
      view.remove()
      setReady(false)
      setHistory({ back: false, forward: false })
      setLog([])
      setTools(false)
    }
  }, [mount, page, bridge, remote])
  useEffect(() => {
    if (visible && !mount && !popped) address.current?.focus()
    if (!visible || !mount || !ready) return
    return bridge.on('browser.navigate', ({ direction, guest: id }) => {
      const view = guest.current
      if (!view || (id !== null && view.getWebContentsId() !== id)) return
      if (direction === 'reload') view.reload()
      if (direction === 'close') {
        if (!tab) bridge.send('window.control', { action: 'close' })
        else workspace.browser.closeActive(tab, () => workspace.sidebar.set(null))
      }
      if (direction === 'back' && view.canGoBack()) view.goBack()
      if (direction === 'forward' && view.canGoForward()) view.goForward()
    })
  }, [bridge, visible, mount, popped, ready, tab, workspace])
  const error = (reason: unknown) => setProblem(reason instanceof Error ? reason.message : String(reason))
  const navigate = () => {
    const url = addressOf(value ?? location.url)
    if (!url) {
      setProblem(t.t('preview.web.failedToLoad'))
      return
    }
    setProblem('')
    setFailed('')
    setValue(null)
    const view = guest.current
    if (view)
      void reachable(url).then(target =>
        view.loadURL(target).catch(reason => {
          if (!String(reason).includes('ERR_ABORTED')) setFailed(String(reason))
        }),
      )
    else page.location.set({ url, title: '' })
  }
  const capture = () => {
    const view = guest.current
    if (!tab || !view || !ready || tab !== workspace.tabs.active.get()) return
    setProblem('')
    const started = navigation.current
    // Freeze the visible page now, even if another upload is waiting for retry.
    const shot = bridge
      .invoke('browser.capture', { guest: view.getWebContentsId() })
      .then(png => {
        if (guest.current !== view || navigation.current !== started || workspace.tabs.active.get() !== tab)
          return new UploadSourceLost('The page or chat changed during capture.')
        return png
      })
      .catch(
        (reason: unknown) => new UploadSourceLost(reason instanceof Error ? reason.message : String(reason)),
      )
    tab.buffer.uploads.add('preview.png', async signal => {
      const png = await shot
      if (png instanceof UploadSourceLost) throw png
      signal.throwIfAborted()
      const client = await backends.client(tab.profile)
      signal.throwIfAborted()
      const item = await client.call('attachments.put', {
        name: 'preview.png',
        mime: 'image/png',
        data: png.slice(png.indexOf(',') + 1),
      })
      return () => tab.buffer.files(files => [...files, item])
    })
  }
  const pop = () => {
    if (!tab) return bridge.send('window.control', { action: 'close' })
    void popOut(bridge, page).catch(error)
  }
  return (
    <section className="preview-browser" hidden={!visible}>
      {popped ? (
        <button className="preview-recall" type="button" onClick={pop}>
          {t.t('preview.openPreview')}
        </button>
      ) : (
        <>
          <form
            className="preview-address"
            onSubmit={event => {
              event.preventDefault()
              navigate()
            }}
          >
            {button('arrow-left', t.t('preview.web.goBack'), () => guest.current?.goBack(), !history.back)}
            {button(
              'arrow-right',
              t.t('preview.web.goForward'),
              () => guest.current?.goForward(),
              !history.forward,
            )}
            {button('refresh', t.t('preview.web.reload'), () => guest.current?.reload(), !mount)}
            <input
              type="text"
              aria-label={t.t('preview.web.address')}
              placeholder={t.t('preview.web.addressPlaceholder')}
              value={value ?? location.url}
              ref={address}
              onChange={event => setValue(event.currentTarget.value)}
              onFocus={event => event.currentTarget.select()}
              onKeyDown={event => {
                if (event.key === 'Escape') {
                  setValue(null)
                  setProblem('')
                }
              }}
            />
            <button type="submit" aria-label={t.t('preview.openPreview')}>
              <Codicon name="arrow-right" />
            </button>
          </form>
          <div className="preview-actions">
            {button(
              'terminal',
              t.t(consoleOpen ? 'preview.web.hideConsole' : 'preview.web.showConsole'),
              () => setConsoleOpen(!consoleOpen),
            )}
            {button(
              'tools',
              t.t(tools ? 'preview.web.hideDevTools' : 'preview.web.openDevTools'),
              () => (tools ? guest.current?.closeDevTools() : guest.current?.openDevTools()),
              !ready,
            )}
            {tab &&
              button('device-camera', t.t('settings.subpages.screenCapture'), capture, !ready || !!failed)}
            {button(
              'link-external',
              t.t('preview.openInExternal'),
              () => void bridge.invoke('shell.openExternal', { url: location.url }).catch(error),
              !/^https?:/.test(location.url),
            )}
            {button(
              tab ? 'multiple-windows' : 'screen-normal',
              t.t(tab ? 'preview.popOut' : 'preview.popIn'),
              pop,
              !location.url,
            )}
          </div>
          {problem && (
            <p role="alert" className="preview-problem">
              {problem}
            </p>
          )}
          {!mount && (
            <div className="preview-blank">
              <Codicon name="globe" />
              <p>{t.t('preview.web.blankPageBody')}</p>
            </div>
          )}
          {failed && (
            <div className="preview-blank" role="alert">
              <strong>{t.t('preview.web.failedToLoad')}</strong>
              <p>{failed}</p>
              {remote && loopbackTarget(location.url) !== null && <p>{t.t('preview.web.remoteLoopback')}</p>}
              <button type="button" onClick={navigate}>
                {t.t('preview.web.tryAgain')}
              </button>
            </div>
          )}
          <div className="preview-guest" hidden={!mount || !!failed} ref={host} />
          {consoleOpen && (
            <pre role="log" className="preview-console">
              {log.join('\n')}
            </pre>
          )}
        </>
      )}
    </section>
  )
}

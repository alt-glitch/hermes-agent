import type { MessageId } from '@hermes/wire'
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { useServices } from '../app/services'
import type { LiveSession } from '../session/live'
import { Codicon } from '../ui/icon'
import type { LibraryItem } from './library'
import { readDelivery } from './remote'
import { widgetDocument, widgetEvent, widgetTheme, type Proposal, type Receipt } from './widget-runtime'

interface Props {
  readonly live: LiveSession
  readonly item: LibraryItem
  readonly message: MessageId
  readonly initialHeight: number
}

const Frame = ({ live, item, message, initialHeight, html }: Props & { readonly html: string }) => {
  const { t } = useServices()
  const frame = useRef<HTMLIFrameElement>(null)
  const [height, resize] = useState(initialHeight)
  const [proposal, propose] = useState<Proposal | null>(null)
  const pending = useRef<Proposal | null>(null)
  const [token] = useState(() => crypto.randomUUID())
  const srcDoc = useMemo(() => widgetDocument(html, token), [html, token])
  const reply = (id: number, receipt: Receipt) =>
    frame.current?.contentWindow?.postMessage({ id, receipt }, '*')
  useLayoutEffect(() => {
    const child = frame.current?.contentWindow
    if (!child) return
    let last = -Infinity
    const receive = (event: MessageEvent<unknown>) => {
      if (event.source !== child || event.origin !== 'null') return
      const now = performance.now()
      const action = widgetEvent(event.data, token, now - last, pending.current !== null)
      if (!action) return
      switch (action.kind) {
        case 'size':
          resize(previous => (Math.abs(previous - action.height) > 2 ? action.height : previous))
          break
        case 'proposal':
          last = now
          pending.current = action.request
          propose(action.request)
          break
        case 'reject':
          reply(action.id, action.reason)
          break
      }
    }
    const observer = new MutationObserver(() => child.postMessage({ theme: widgetTheme() }, '*'))
    observer.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ['class', 'style', 'data-shell'],
    })
    window.addEventListener('message', receive)
    return () => {
      observer.disconnect()
      window.removeEventListener('message', receive)
      pending.current = null
    }
  }, [token, srcDoc])
  const settle = (request: Proposal, allow: boolean) => {
    if (pending.current !== request) return
    pending.current = null
    propose(null)
    if (!allow) return reply(request.id, { ok: false, error: 'cancelled' })
    const from = frame.current?.contentWindow
    const done = (result: Receipt) => {
      if (from === frame.current?.contentWindow) reply(request.id, result)
    }
    void live
      .send({ text: request.prompt, attachments: [], widget: { message, identity: item.identity } })
      .then(
        receipt => done('refused' in receipt ? { ok: false, error: 'undelivered' } : { ok: true }),
        () => done({ ok: false, error: 'undelivered' }),
      )
  }
  useEffect(() => {
    if (!proposal) return
    const timeout = window.setTimeout(() => {
      if (pending.current === proposal) {
        pending.current = null
        propose(null)
        reply(proposal.id, { ok: false, error: 'undelivered' })
      }
    }, 110_000)
    return () => window.clearTimeout(timeout)
  }, [proposal])
  return (
    <span className="widget">
      <iframe
        ref={frame}
        title={item.label}
        sandbox="allow-scripts"
        referrerPolicy="no-referrer"
        allow="camera 'none'; microphone 'none'; geolocation 'none'; clipboard-read 'none'; clipboard-write 'none'"
        style={{ height }}
        srcDoc={srcDoc}
      />
      {proposal && (
        <span className="widget-confirm">
          <strong>
            <Codicon name="browser" /> {item.label}
          </strong>
          <span dir="auto">{proposal.prompt}</span>
          <span>
            <button type="button" onClick={() => settle(proposal, false)}>
              {t.t('common.cancel')}
            </button>
            <button type="button" onClick={() => settle(proposal, true)}>
              {t.t('composer.send')}
            </button>
          </span>
        </span>
      )}
    </span>
  )
}

export const Widget = (props: Props) => {
  const { backends, t } = useServices()
  const { item, message } = props
  const [revision, update] = useState(0)
  const [source, setSource] = useState<{ html: string; version: number } | null>(null)
  const [failed, fail] = useState(false)
  useEffect(() => {
    let active = true
    const read = async () => {
      const file = await readDelivery(backends, { ...item, message })
      if (file.mime !== 'text/html' && file.mime !== 'application/xhtml+xml') throw new Error(item.label)
      const text = new TextDecoder().decode(Uint8Array.fromBase64(file.data))
      if (!text || text.includes('\0')) throw new Error(item.label)
      return text
    }
    void read().then(
      text => {
        if (!active) return
        fail(false)
        setSource(previous =>
          previous?.html === text ? previous : { html: text, version: (previous?.version ?? 0) + 1 },
        )
        return undefined
      },
      () => {
        if (active) fail(true)
      },
    )
    return () => {
      active = false
    }
  }, [item, message, revision, backends])

  if (failed)
    return (
      <span className="widget-confirm" role="alert">
        {t.t('rightSidebar.couldNotPreview', { path: item.value })}
        <button type="button" onClick={() => update(value => value + 1)}>
          {t.t('common.retry')}
        </button>
      </span>
    )
  if (!source) return <span>{t.t('preview.loading')}</span>
  return <Frame key={source.version} {...props} html={source.html} />
}

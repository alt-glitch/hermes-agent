import { mediaGuest, mediaProviders } from '@hermes/desktop-ipc'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { useChatProfile } from '../app/chat-profile'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { Codicon } from '../ui/icon'
import { useEmbedSettings } from './preferences'
import './embed.css'

type Guest = NonNullable<ReturnType<typeof mediaGuest>>

// By default wheel events over a map should still scroll the conversation.
const MapCover = () => {
  const [interactive, setInteractive] = useState(false)
  useEffect(() => {
    const keys = (event: KeyboardEvent) => setInteractive(event.metaKey || event.ctrlKey)
    const blur = () => setInteractive(false)
    window.addEventListener('keydown', keys)
    window.addEventListener('keyup', keys)
    window.addEventListener('blur', blur)
    return () => {
      window.removeEventListener('keydown', keys)
      window.removeEventListener('keyup', keys)
      window.removeEventListener('blur', blur)
    }
  }, [])
  return interactive ? null : (
    <span className="media-cover">
      <span>Hold {navigator.platform.startsWith('Mac') ? '⌘' : 'Ctrl'} to zoom</span>
    </span>
  )
}

/** A granted player never enters the chat's document. The temporary
 * partition's protocol handler in main serves the wrapper, without IPC. */
const Player = ({ guest, resize }: { readonly guest: Guest; readonly resize: (height: number) => void }) => {
  const { t } = useServices()
  const host = useRef<HTMLSpanElement>(null)
  const [failed, fail] = useState(false)
  const { src, partition, descriptor } = guest
  const label = mediaProviders[descriptor.provider]
  useEffect(() => {
    const pane = host.current
    if (!pane || failed) return
    const view = document.createElement('webview')
    view.setAttribute('partition', partition)
    view.setAttribute('src', src)
    view.setAttribute('aria-label', label)
    const unavailable = () => {
      if (view.isConnected) fail(true)
    }
    view.addEventListener('did-fail-load', event => {
      if (event.errorCode !== -3 && (event.isMainFrame || event.validatedURL === descriptor.player))
        unavailable()
    })
    view.addEventListener('render-process-gone', unavailable)
    if (descriptor.provider === 'twitter' || descriptor.provider === 'instagram') {
      view.addEventListener('page-title-updated', event => {
        const height = Number(event.title)
        if (view.isConnected && Number.isInteger(height) && height >= 100 && height <= 1200) resize(height)
      })
    }
    // Do not spawn a process for every link in a long restored transcript.
    // Once mounted the player stays alive across scrolling so audio continues.
    const observer = new IntersectionObserver(
      entries => {
        if (!pane.isConnected || !entries.some(entry => entry.isIntersecting)) return
        observer.disconnect()
        pane.append(view)
      },
      { rootMargin: '200px' },
    )
    observer.observe(pane)
    return () => {
      observer.disconnect()
      view.remove()
    }
  }, [src, partition, label, descriptor.player, descriptor.provider, failed, resize])
  if (failed)
    return (
      <span role="alert" className="media-ask">
        {t.t('preview.web.embeddedPreviewHint')}
        <button type="button" onClick={() => fail(false)}>
          {t.t('common.retry')}
        </button>
      </span>
    )
  return (
    <>
      <span ref={host} className="media-player" />
      {(descriptor.provider === 'googlemaps' || descriptor.provider === 'openstreetmap') && <MapCover />}
    </>
  )
}

const Card = ({
  guest,
  granted,
  allow,
  link,
}: {
  readonly guest: Guest
  readonly granted: boolean
  readonly allow: () => void
  readonly link: ReactNode
}) => {
  const { t } = useServices()
  const [once, setOnce] = useState<boolean | null>(null)
  const { descriptor } = guest
  const [height, resize] = useState(descriptor.height)
  const label = mediaProviders[descriptor.provider]
  const visible = once ?? granted
  const size = descriptor.ratio ? { aspectRatio: descriptor.width + '/' + descriptor.height } : { height }
  const maxWidth = descriptor.ratio
    ? `min(${descriptor.width}px, calc(33dvh * ${descriptor.width / descriptor.height}))`
    : descriptor.width
  return (
    <span className="media-card not-prose" data-media={descriptor.provider} style={{ maxWidth }}>
      <span className="media-box" style={size}>
        {visible ? (
          <Player guest={guest} resize={resize} />
        ) : (
          <span className="media-ask">
            <button type="button" onClick={() => setOnce(true)}>
              <Codicon name="play" /> Load {label}
            </button>
            {!granted && (
              <button type="button" onClick={allow}>
                Always allow {label}
              </button>
            )}
          </span>
        )}
      </span>
      <span className="media-actions">
        {link}
        {visible && (
          <button type="button" aria-label={t.t('common.close')} onClick={() => setOnce(false)}>
            <Codicon name="close" />
          </button>
        )}
      </span>
    </span>
  )
}

/** Only an unlabeled autolink from a settled assistant reply reaches here.
 * Changing privacy settings immediately tears down previously allowed players. */
export const EmbeddedLink = ({ source, link }: { readonly source: string; readonly link: ReactNode }) => {
  const { look } = useServices()
  const profile = useChatProfile()
  const dark = useStore(look, state => state.theme === 'dark')
  const { mode, allowed, allow } = useEmbedSettings()
  if (mode === 'off') return link
  const guest = mediaGuest(source, profile, dark)
  if (!guest) return link
  const { provider } = guest.descriptor
  const granted = mode === 'always' || allowed.includes(provider)
  return (
    <Card
      key={guest.partition + ':' + guest.descriptor.source + ':' + String(granted)}
      guest={guest}
      link={link}
      granted={granted}
      allow={() => allow(provider)}
    />
  )
}

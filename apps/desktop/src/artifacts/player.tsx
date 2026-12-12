/** A transcript row can remount during streaming. The new element resumes
 * the same delivery without keeping media bytes alive after unmount. */
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { useServices } from '../app/services'
import { createResource } from '../core/latest'
import { useStore } from '../core/react'
import { unwrap } from '../workspace/watch'
import { localPath, type LibraryItem } from './library'
import { clipKey } from './playback'
import { readRemote, remoteUrl } from './remote'
import { useAvailable } from './use-outputs'

export const playable = /\.(?:mp3|m4a|ogg|wav|flac|opus|mp4|m4v|webm|mov|mkv|avi)$/i

const Video = ({
  clip,
  src,
  failed,
}: {
  readonly clip: string
  readonly src: string
  readonly failed: () => void
}) => {
  const {
    workspace: { videoPlayback: playback, tabs },
  } = useServices()
  const speed = useStore(playback.speed)
  const node = useRef<HTMLVideoElement>(null)
  useLayoutEffect(() => {
    const video = node.current
    if (!video) return
    video.defaultPlaybackRate = speed
    video.playbackRate = speed
  }, [speed, src])
  useLayoutEffect(() => {
    const video = node.current
    if (!video) return
    const tab = tabs.active.get()
    const previous = playback.recall(clip)
    if (previous) {
      video.currentTime = previous.time
      if (!previous.paused) void video.play().catch(() => undefined)
    }
    return () => {
      const paused = video.paused || tab !== tabs.active.get()
      playback.remember(clip, video.ended ? 0 : video.currentTime, paused)
      video.pause()
    }
  }, [clip, src, playback, tabs])
  return (
    <video
      ref={node}
      controls
      playsInline
      preload="none"
      src={src}
      onError={failed}
      onRateChange={event => playback.setSpeed(event.currentTarget.playbackRate)}
    />
  )
}

export const Player = ({ item }: { readonly item: LibraryItem }) => {
  const available = useAvailable(item)
  return available ? <Clip key={clipKey(item)} item={item} /> : null
}

const Clip = ({ item }: { readonly item: LibraryItem }) => {
  const { bridge, backends, t } = useServices()
  const [failed, setFailed] = useState(false)
  const content = useMemo(
    () =>
      createResource(async () => {
        const path = localPath(item)
        if (path) {
          const file = unwrap(await bridge.invoke('fs.readDataUrl', { path }))
          return { mime: file.mime, src: file.dataUrl }
        }
        const file = await readRemote(backends, item)
        return { mime: file.mime, src: remoteUrl(file) }
      }),
    [bridge, backends, item],
  )
  useEffect(() => {
    void content.load(item.key)
  }, [content, item.key])
  const state = useStore(content.state)
  if (state.status === 'idle' || state.status === 'loading') return null
  const file = state.value
  if (!failed && state.status === 'ready' && file) {
    if (file.mime.startsWith('audio/'))
      return <audio controls preload="metadata" src={file.src} onError={() => setFailed(true)} />
    if (file.mime.startsWith('video/'))
      return <Video clip={clipKey(item)} src={file.src} failed={() => setFailed(true)} />
  }
  return (
    <button
      className="clip-retry"
      type="button"
      onClick={() => {
        setFailed(false)
        void content.load(item.key)
      }}
    >
      {t.t('common.retry')}
    </button>
  )
}

/** Profile-owned companion. Only the active chat drives it, including in the detached window. */
import { isProfileId } from '@hermes/desktop-ipc'
import { parseJson } from '@hermes/wire'
import { useEffect, useRef, useState, type CSSProperties, type MouseEvent } from 'react'
import { useChatTab } from '../app/chat-profile'
import { useServices } from '../app/services'
import { useConfigValue } from '../settings/fields'
import { usePrefFlag } from '../settings/machine'
import { settingsRoute } from '../settings/tabs'
import './pet.css'

export const PET_ROAM = 'hermes.desktop.pet-roam.v1'
const DETACHED = 'hermes.desktop.pet-overlay-active.v1'
const BOUNDS = 'hermes.desktop.pet-overlay-bounds.v1'
const MODERN = { idle: 0, wave: 3, jump: 4, failed: 5, waiting: 6, run: 7, review: 8 }
const LEGACY = { idle: 0, wave: 1, run: 2, failed: 3, review: 4, jump: 5, waiting: 0 }
type Mood = keyof typeof MODERN
interface Sprite {
  readonly profile: string
  readonly slug: string
  readonly scale: number
  readonly mood: Mood
  readonly preview?: string
}

export const petScale = (scale: unknown) =>
  typeof scale === 'number' && Number.isFinite(scale) ? Math.min(3, Math.max(0.1, scale)) : 0.33
const size = (scale: number) => ({ width: Math.round(192 * scale), height: Math.round(208 * scale) })

/** Rows are padded to a rectangle. A short action must never blink into transparent cells. */
const countFrames = (sheet: HTMLImageElement) => {
  const canvas = document.createElement('canvas')
  const cols = Math.min(Math.floor(sheet.width / 192), 6)
  canvas.width = cols * 192
  canvas.height = 208
  const context = canvas.getContext('2d', { willReadFrequently: true })
  return Array.from({ length: Math.floor(sheet.height / 208) }, (_, row) => {
    if (!context) return cols
    context.clearRect(0, 0, canvas.width, canvas.height)
    context.drawImage(sheet, 0, -row * 208)
    for (let column = 0; column < cols; column++) {
      const { data } = context.getImageData(column * 192, 0, 192, 208)
      let alpha = 3
      while (alpha < data.length && (data[alpha] ?? 0) <= 8) alpha += 4
      if (alpha >= data.length) return column
    }
    return cols
  })
}

interface Sheet {
  readonly image: HTMLImageElement
  readonly counts: readonly number[]
}

export const PetSprite = ({ profile, slug, scale, mood, preview }: Sprite) => {
  const { backends } = useServices()
  const [sheet, setSheet] = useState<Sheet | null>(null)
  useEffect(() => {
    let live = true
    setSheet(null)
    const load = async () => {
      const asset = preview
        ? { content_type: 'image/webp', data: preview }
        : await (await backends.client(profile)).call('pets.read', { slug })
      if (!live) return
      const image = new Image()
      image.src = 'data:' + asset.content_type + ';base64,' + asset.data
      await image.decode()
      if (live) setSheet({ image, counts: countFrames(image) })
    }
    void load().catch(() => {
      if (live) setSheet(null)
    })
    return () => {
      live = false
    }
  }, [backends, profile, slug, preview])
  if (!sheet) return null
  const rows = sheet.counts.length
  const columns = Math.floor(sheet.image.width / 192)
  const action = (rows >= 9 ? MODERN : LEGACY)[mood]
  const row = sheet.counts[action] ? action : 0
  const frames = sheet.counts[row] || 1
  const { width, height } = size(scale)
  const style = {
    width,
    height,
    backgroundImage: 'url(' + sheet.image.src + ')',
    backgroundSize: width * columns + 'px ' + height * rows + 'px',
    backgroundPositionY: -row * height,
    '--pet-end': -frames * width + 'px',
    animationTimingFunction: 'steps(' + frames + ',end)',
  } as CSSProperties
  return <span aria-hidden className="pet-sprite" style={style} />
}

/** A finished turn celebrates or sulks briefly, never on opening a saved transcript. */
const useMood = (): Mood => {
  const { conversations } = useServices()
  const { profile, route } = useChatTab()
  const session = route.kind === 'session' ? route.session : null
  const [mood, setMood] = useState<Mood>('idle')
  useEffect(() => {
    setMood('idle')
    if (!session) return
    let live = true
    let off: (() => void) | undefined
    let timer: ReturnType<typeof setTimeout> | undefined
    void conversations.open(profile, session).then(
      ({ transcript }) => {
        if (!live) return
        let active = transcript.get().turn?.id
        const update = () => {
          const { turn, prompts, extras } = transcript.get()
          if (turn) {
            clearTimeout(timer)
            active = turn.id
            setMood(
              prompts.length
                ? 'waiting'
                : turn.tools.some(tool => tool.status === 'running')
                  ? 'run'
                  : 'review',
            )
          } else if (active) {
            const end = Array.from(extras.values()).find(
              ({ row }) => row.kind === 'turn-end' && row.turn === active,
            )?.row
            active = undefined
            if (end?.kind === 'turn-end' && end.outcome === 'interrupted') {
              setMood('idle')
              return
            }
            setMood(end ? 'failed' : 'jump')
            timer = setTimeout(() => setMood('idle'), 2400)
          }
        }
        off = transcript.subscribe(update)
        return update()
      },
      () => undefined,
    )
    return () => {
      live = false
      off?.()
      clearTimeout(timer)
    }
  }, [conversations, profile, session])
  return mood
}

interface Point {
  readonly x: number
  readonly y: number
}
const point = (value: unknown): value is Point =>
  typeof value === 'object' &&
  value !== null &&
  'x' in value &&
  Number.isInteger(value.x) &&
  'y' in value &&
  Number.isInteger(value.y)

const remembered = (raw: string | undefined): Point | null => {
  if (!raw) return null
  const value = parseJson(raw)
  return point(value) ? { x: value.x, y: value.y } : null
}

const dragPosition = (x: number, y: number, scale: number): Point => {
  const { width, height } = size(scale)
  return {
    x: Math.round(Math.max(0, Math.min(innerWidth - width, x))),
    y: Math.round(Math.max(0, Math.min(innerHeight - height, y))),
  }
}

const Companion = ({ profile, slug, scale }: Omit<Sprite, 'mood'>) => {
  const { bridge, navigate, settings, prefs, writePrefs, t, toasts } = useServices()
  const [roam] = usePrefFlag(PET_ROAM, false)
  const [popped] = usePrefFlag(DETACHED, false)
  const [position, setPosition] = useState<Point | null>(null)
  const [hover, setHover] = useState(false)
  const [dragging, setDragging] = useState(false)
  const drag = useRef<Point | null>(null)
  const moved = useRef(false)
  const origin = useRef<Point | null>(null)
  const mood = useMood()
  const state = JSON.stringify({ profile, slug, scale, mood })
  useEffect(() => {
    if (!popped) return
    const publish = () => bridge.send('window.publish', { to: 'pet', state })
    const off = bridge.on('pet.requested', request => {
      if (request.type === 'ready') publish()
      if (request.type === 'pop-in') void writePrefs({ [DETACHED]: 'false' })
      if (request.type === 'bounds' && request.bounds)
        void writePrefs({ [BOUNDS]: JSON.stringify(request.bounds) })
    })
    publish()
    return off
  }, [popped, bridge, state, writePrefs])
  useEffect(() => {
    if (!popped) return
    let live = true
    const saved = remembered(prefs.get()[BOUNDS])
    const initial = origin.current ?? saved ?? dragPosition(innerWidth - 120, innerHeight - 220, scale)
    origin.current = null
    bridge.invoke('pet.open', { bounds: { ...initial, ...size(scale) }, screen: initial === saved }).then(
      rect => live && void writePrefs({ [BOUNDS]: JSON.stringify(rect) }),
      reason => {
        if (live) {
          void writePrefs({ [DETACHED]: 'false' })
          toasts.show({ kind: 'error', message: String(reason) })
        }
      },
    )
    return () => {
      live = false
    }
  }, [popped, scale, bridge, prefs, writePrefs, toasts])
  useEffect(() => {
    if (!popped) return
    return () => bridge.send('pet.close')
  }, [bridge, popped])
  useEffect(() => {
    const resize = () => setPosition(current => current && dragPosition(current.x, current.y, scale))
    resize()
    window.addEventListener('resize', resize)
    return () => window.removeEventListener('resize', resize)
  }, [scale])

  if (popped) return null
  const pop = (event: MouseEvent<HTMLButtonElement>) => {
    event.preventDefault()
    const rect = event.currentTarget.getBoundingClientRect()
    origin.current = { x: Math.round(rect.x), y: Math.round(rect.y) }
    void writePrefs({ [DETACHED]: 'true' })
  }
  const walking = roam && mood === 'idle' && !dragging
  return (
    <button
      type="button"
      className="pet-companion"
      data-roam={walking}
      data-mood={mood}
      style={
        { left: position?.x, top: position?.y, '--pet-width': size(scale).width + 'px' } as CSSProperties
      }
      title={slug + ' · Shift + ' + t.t('preview.popOut')}
      onPointerEnter={() => setHover(true)}
      onPointerLeave={() => setHover(false)}
      onPointerDown={event => {
        if (event.button !== 0) return
        event.currentTarget.setPointerCapture(event.pointerId)
        const rect = event.currentTarget.getBoundingClientRect()
        drag.current = { x: event.clientX - rect.x, y: event.clientY - rect.y }
        moved.current = false
        setPosition({ x: rect.x, y: rect.y })
        setDragging(true)
      }}
      onPointerMove={event => {
        if (!drag.current || !dragging) return
        const next = dragPosition(event.clientX - drag.current.x, event.clientY - drag.current.y, scale)
        const { x, y } = event.currentTarget.getBoundingClientRect()
        if (Math.hypot(x - next.x, y - next.y) < 3) return
        moved.current = true
        setPosition(next)
      }}
      onLostPointerCapture={() => {
        drag.current = null
        setDragging(false)
      }}
      onContextMenu={pop}
      onClick={event => {
        if (moved.current && event.detail > 0) return
        if (event.shiftKey) pop(event)
        else {
          settings.scope.set(profile)
          navigate(settingsRoute('config:appearance', 'pet'))
        }
      }}
    >
      <PetSprite profile={profile} slug={slug} scale={scale} mood={hover ? 'wave' : walking ? 'run' : mood} />
    </button>
  )
}

export const PetCompanion = () => {
  const { backends } = useServices()
  const { profile } = useChatTab()
  const on = useConfigValue('display.pet.enabled', profile).value === true
  const saved = useConfigValue('display.pet.slug', profile).value
  const scale = petScale(useConfigValue('display.pet.scale', profile).value)
  const [first, setFirst] = useState<{ profile: string; slug: string } | null>(null)
  useEffect(() => {
    if (!on || saved) return
    let live = true
    void backends
      .client(profile)
      .then(client => client.call('pets.list', {}))
      .then(
        ({ pets }) => live && pets[0] && setFirst({ profile, slug: pets[0].slug }),
        () => undefined,
      )
    return () => {
      live = false
    }
  }, [saved, on, profile, backends])
  const slug = typeof saved === 'string' && saved ? saved : first?.profile === profile ? first.slug : null
  return on && slug ? <Companion profile={profile} slug={slug} scale={scale} /> : null
}

const isSprite = (data: unknown): data is Sprite =>
  typeof data === 'object' &&
  data !== null &&
  'profile' in data &&
  typeof data.profile === 'string' &&
  isProfileId(data.profile) &&
  'slug' in data &&
  typeof data.slug === 'string' &&
  data.slug.length > 0 &&
  !data.slug.startsWith('.') &&
  !/[\\/:\p{Cc}]/u.test(data.slug) &&
  'scale' in data &&
  typeof data.scale === 'number' &&
  data.scale === petScale(data.scale) &&
  'mood' in data &&
  typeof data.mood === 'string' &&
  Object.hasOwn(MODERN, data.mood)

export const publishedSprite = (json: string): Sprite | null => {
  const data = parseJson(json)
  return isSprite(data) ? data : null
}

export const PetWindow = () => {
  const { bridge, t } = useServices()
  const [sprite, setSprite] = useState<Sprite | null>(null)
  const drag = useRef<Point | null>(null)
  const moved = useRef(false)
  useEffect(() => {
    const off = bridge.on('window.published', json => {
      const value = publishedSprite(json)
      if (value) setSprite(value)
    })
    bridge.send('pet.request', { type: 'ready' })
    return off
  }, [bridge])
  return (
    <div className="pet-window">
      {sprite && (
        <button
          className="pet-companion"
          type="button"
          title={sprite.slug + ' · Shift + ' + t.t('preview.popIn')}
          onPointerDown={event => {
            if (event.button !== 0) return
            event.currentTarget.setPointerCapture(event.pointerId)
            drag.current = { x: event.screenX, y: event.screenY }
            moved.current = false
            bridge.send('overlay.move', { phase: 'start' })
          }}
          onPointerMove={event => {
            if (!drag.current) return
            if (Math.hypot(event.screenX - drag.current.x, event.screenY - drag.current.y) < 3) return
            moved.current = true
            bridge.send('overlay.move', { phase: 'move' })
          }}
          onLostPointerCapture={() => {
            drag.current = null
            bridge.send('overlay.move', { phase: 'end' })
            bridge.send('pet.request', {
              type: 'bounds',
              bounds: { x: screenX, y: screenY, width: innerWidth, height: innerHeight },
            })
          }}
          onContextMenu={event => {
            event.preventDefault()
            bridge.send('pet.request', { type: 'pop-in' })
          }}
          onClick={event => {
            if (!moved.current || event.detail === 0)
              bridge.send('pet.request', { type: event.shiftKey ? 'pop-in' : 'toggle-app' })
          }}
        >
          <PetSprite {...sprite} />
        </button>
      )}
    </div>
  )
}

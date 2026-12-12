import { field, parseJson } from '@hermes/wire'
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { useServices } from '../app/services'
import { guestRect } from '../browser/guidance'
import { useStore } from '../core/react'
import { pick } from '../settings/store'
import {
  RETIRED_KEY,
  retiredTips,
  TIPS_KEY,
  TOURS_KEY,
  LIFETIME_KEY,
  lifetimeChange,
  explicitGuidance,
} from '../settings/guidance'
import { Popover, PopoverAnchor, PopoverContent } from '../ui/popover'
import { advance, anchor, type Tutorial } from './tour'
import './tour.css'

/** The ring and Radix's arrow follow the same live control through layout changes. */
const Spotlight = ({ node }: { readonly node: HTMLElement | null }) => {
  const ring = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    if (!node) return
    const measure = () => {
      if (!ring.current) return
      const { x, y, width, height } = node.getBoundingClientRect()
      Object.assign(ring.current.style, {
        left: x + 'px',
        top: y + 'px',
        width: width + 'px',
        height: height + 'px',
      })
    }
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(node)
    window.addEventListener('scroll', measure, true)
    window.addEventListener('resize', measure)
    return () => {
      observer.disconnect()
      window.removeEventListener('scroll', measure, true)
      window.removeEventListener('resize', measure)
    }
  }, [node])
  return createPortal(<div aria-hidden className="tour-spotlight" ref={ring} />, document.body)
}

/** A guest supplies coordinates, never markup. Keep the highlight and
 * controls in the host and close if the named target or document changes. */
const GuestAnchor = ({ current }: { readonly current: Tutorial }) => {
  const { tutorial } = useServices()
  const preview = current.preview
  const control = current.steps[current.index]?.control
  const [rect, setRect] = useState(() => preview && guestRect(preview.view, control ?? null))
  useLayoutEffect(() => {
    if (!preview) return
    const close = () => {
      if (tutorial.get() === current) tutorial.set(null)
    }
    if (!preview.active()) return close()
    let timer: number
    let disposed = false
    const move = async () => {
      try {
        const items = await preview.inspect()
        if (disposed) return
        const found =
          control &&
          items.find(
            item =>
              item.selector === control.selector &&
              item.role === control.role &&
              item.label === control.label,
          )
        if (control && !found) return close()
        const next = guestRect(preview.view, found ?? null)
        setRect(last =>
          last &&
          last.x === next.x &&
          last.y === next.y &&
          last.width === next.width &&
          last.height === next.height
            ? last
            : next,
        )
        timer = window.setTimeout(() => void move(), 300)
      } catch {
        close()
      }
    }
    const stop = preview.watch(close)
    void move()
    return () => {
      disposed = true
      stop()
      window.clearTimeout(timer)
    }
  }, [preview, control, current, tutorial])
  return (
    rect &&
    createPortal(
      <PopoverAnchor
        aria-hidden
        className={control ? 'tour-spotlight' : 'tour-center'}
        style={{ left: rect.x, top: rect.y, width: rect.width, height: rect.height }}
      />,
      document.body,
    )
  )
}

const Guide = ({ current }: { readonly current: Tutorial }) => {
  const services = useServices()
  const { t, tutorial, writePrefs, prefs } = services
  const step = current.steps[current.index]
  const marker = step?.target
  const node = marker ? anchor(marker) : null
  useLayoutEffect(() => {
    if (!marker) return
    if (!node) return tutorial.set(null)
    // An agent's model pill can disappear, or the sidebar can be folded.
    const check = () => {
      if (anchor(marker) !== node) tutorial.set(null)
    }
    const observer = new ResizeObserver(check)
    observer.observe(node)
    return () => observer.disconnect()
  }, [marker, node, tutorial])
  if (!step || (marker && !node)) return null
  const tip = current.tip
  const close = () => {
    if (tutorial.get() === current) tutorial.set(null)
  }
  const dismiss = () => {
    close()
    if (!tip) return
    const value = prefs.get()[RETIRED_KEY]
    const retired = new Set(retiredTips(value))
    retired.add(tip)
    void writePrefs({ [RETIRED_KEY]: JSON.stringify([...retired]) }, { [RETIRED_KEY]: value ?? null }).catch(
      error => {
        services.toasts.show({
          kind: 'error',
          message: error instanceof Error ? error.message : String(error),
        })
      },
    )
  }
  const last = current.index + 1 === current.steps.length
  return (
    <Popover
      open
      onOpenChange={open => {
        if (!open) close()
      }}
    >
      {!tip && !current.preview && <Spotlight node={node} />}
      {current.preview ? (
        <GuestAnchor current={current} />
      ) : node ? (
        <PopoverAnchor virtualRef={{ current: node }} />
      ) : (
        <PopoverAnchor className="tour-center" />
      )}
      <PopoverContent
        variant={tip ? 'accent' : 'default'}
        data-guidance={tip ? 'tip' : 'tour'}
        side={step.side}
        updatePositionStrategy={current.preview ? 'always' : 'optimized'}
        aria-label={step.title || step.text}
        onOpenAutoFocus={event => {
          if (tip) event.preventDefault()
        }}
        onCloseAutoFocus={event => event.preventDefault()}
        onKeyDown={event => {
          if (!tip && (event.key === 'ArrowRight' || event.key === 'ArrowLeft')) {
            event.preventDefault()
            advance(services, event.key === 'ArrowRight' ? 'next' : 'prev')
          }
        }}
      >
        <button
          type="button"
          data-dismiss
          aria-label={t.t(tip ? 'tips.close' : 'common.close')}
          onClick={dismiss}
        >
          ×
        </button>
        {step.title && <strong>{step.title}</strong>}
        {step.text && <p>{step.text}</p>}
        {!tip && (
          <footer>
            {current.steps.length > 1 && (
              <span>
                {current.index + 1} / {current.steps.length}
              </span>
            )}
            {current.index > 0 && (
              <button type="button" onClick={() => advance(services, 'prev')}>
                {t.t('common.back')}
              </button>
            )}
            <button type="button" data-next onClick={() => advance(services, 'next')}>
              {t.t(last ? 'common.done' : 'common.continue')}
            </button>
          </footer>
        )}
      </PopoverContent>
    </Popover>
  )
}

export const TourHost = () => {
  useGuidance()
  const { tutorial, workspace, prefs, route, backends } = useServices()
  const current = useStore(tutorial)
  const tab = useStore(workspace.tabs.active)
  const visible = useStore(route, here => here.kind === 'session')
  const connected = useStore(backends.attached(tab.profile))
  const enabled = useStore(prefs, values => values[current?.tip ? TIPS_KEY : TOURS_KEY] !== 'false')
  const show = enabled && connected && visible && tab.key === current?.tab
  useLayoutEffect(() => {
    if (!show && current) tutorial.set(null)
  }, [current, show, tutorial])
  return show && current ? (
    <Guide key={current.index + (current.preview ? ':guest' : ':app')} current={current} />
  ) : null
}

const useGuidance = () => {
  const { prefs, writePrefs, workspace, settings, backends, clock, toasts } = useServices()
  const profile = useStore(workspace.tabs.active, tab => tab.profile)
  const attached = useStore(backends.attached(profile))
  const tips = useStore(prefs, values => values[TIPS_KEY])
  const tours = useStore(prefs, values => values[TOURS_KEY])
  const lifetime = useStore(prefs, values => values[LIFETIME_KEY])
  const writes = useRef(Promise.resolve())
  useEffect(() => {
    const check = () => {
      const current = prefs.get()
      const change = lifetimeChange(current, clock())
      if (!change) return
      // Another window may already have retired tutorials and accepted a manual opt-in.
      const expected = Object.fromEntries(Object.keys(change).map(key => [key, current[key] ?? null]))
      void writePrefs(change, expected).catch(() => undefined)
    }
    check()
    if (field(parseJson(lifetime ?? ''), 'autoDisabled') === true) return
    const timer = setInterval(check, 30_000)
    return () => clearInterval(timer)
  }, [prefs, clock, lifetime, writePrefs])

  useEffect(() => {
    if (!attached || lifetimeChange(prefs.get(), clock())) return
    const changes = explicitGuidance(tips, tours)
    if (!Object.keys(changes).length) return
    let active = true
    // A rapid second choice must land after the first write. Keep each write on the
    // gateway/profile captured here, and never dial an inactive agent merely to mirror UI.
    const push = async () => {
      if (!active) return
      const config = settings.config(profile)
      await config.load(profile)
      if (!active) return
      const saved = config.state.get().value
      if (saved && Object.entries(changes).every(([key, value]) => pick(saved.values, key) === value)) return
      const result = await settings.writeBatch(profile, changes)
      if (active && result.status === 'failed') toasts.show({ kind: 'error', message: result.message })
    }
    writes.current = writes.current.then(push).catch(error => {
      if (active)
        toasts.show({ kind: 'error', message: error instanceof Error ? error.message : String(error) })
    })
    return () => {
      active = false
    }
  }, [profile, attached, tips, tours, lifetime, prefs, clock, settings, toasts])
}

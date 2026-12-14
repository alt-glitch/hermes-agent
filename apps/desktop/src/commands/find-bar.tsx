import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { OVERLAY_PAGES } from '../app/routes'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import type { Store } from '../core/store'
import { Codicon } from '../ui/icon'
import { findKey, findQuery, watchMatches, type FindRequest } from './find'
import './find-bar.css'

type Requests = Store<FindRequest | null>

export const FindBar = ({ find }: { readonly find: Requests }) => {
  const request = useStore(find)
  return request && <Search find={find} request={request} />
}

const Search = ({ find, request }: { readonly find: Requests; readonly request: FindRequest }) => {
  const { t, workspace, route } = useServices()
  const input = useRef<HTMLInputElement>(null)
  const bar = useRef<HTMLDivElement>(null)
  const search = useRef<ReturnType<typeof watchMatches> | null>(null)
  const [query, setQuery] = useState('')
  const [label, setLabel] = useState('')
  const [before] = useState(() => document.activeElement)
  const [scope] = useState(() => {
    const current = route.get()
    const overlay = current.kind === 'page' && OVERLAY_PAGES.has(current.page)
    return document.querySelector<HTMLElement>(
      overlay
        ? '.overlay-page-content,.sc-main,.sp-main'
        : '.portal-frame-page,[data-pane-active="true"] [data-find-surface]',
    )
  })
  const close = () => {
    find.set(null)
    if (before instanceof HTMLElement && before.isConnected) before.focus({ preventScroll: true })
  }

  useLayoutEffect(() => {
    if (!scope || !bar.current) return
    const element = bar.current
    const position = () => {
      const bounds = scope.getBoundingClientRect()
      element.style.right =
        Math.min(
          Math.max(8, window.innerWidth - bounds.right + 8),
          Math.max(8, window.innerWidth - element.offsetWidth - 8),
        ) + 'px'
      element.style.top = Math.max(40, bounds.top + 6) + 'px'
    }
    position()
    const observer = new ResizeObserver(position)
    observer.observe(scope)
    window.addEventListener('resize', position)
    return () => {
      observer.disconnect()
      window.removeEventListener('resize', position)
    }
  }, [scope])

  useEffect(() => {
    const original = workspace.tabs.active.get()
    const offRoute = route.subscribe(() => find.set(null))
    const offTab = workspace.tabs.active.subscribe(() => {
      if (workspace.tabs.active.get() !== original) find.set(null)
    })
    return () => {
      offRoute()
      offTab()
    }
  }, [find, route, workspace])

  useEffect(() => {
    if (!query || !scope) {
      setLabel(query ? '0/0' : '')
      return
    }
    findQuery.set({ scope, query })
    const result = watchMatches(scope, query, (ordinal, total) => setLabel(ordinal + '/' + total))
    search.current = result
    return () => {
      result.stop()
      findQuery.set(null)
      search.current = null
    }
  }, [scope, query])

  useEffect(() => {
    if (request.action !== 'focus') return search.current?.step(request.action)
    const frame = requestAnimationFrame(() => {
      input.current?.focus()
      input.current?.select()
    })
    return () => cancelAnimationFrame(frame)
  }, [request])

  useEffect(() => {
    const key = (event: KeyboardEvent) => {
      const action = findKey(event, event.target === input.current)
      if (!action || event.defaultPrevented) return
      event.preventDefault()
      event.stopPropagation()
      if (action === 'close') close()
      else search.current?.step(action)
    }
    window.addEventListener('keydown', key, true)
    return () => window.removeEventListener('keydown', key, true)
  })
  const title = t.t('keybinds.actions.view.findInPage')
  return (
    <div ref={bar} className="page-find" data-slot="find-bar" role="search">
      <input
        ref={input}
        type="search"
        aria-label={title}
        placeholder={title}
        value={query}
        onChange={event => setQuery(event.currentTarget.value)}
      />
      <output aria-live="polite">{label}</output>
      <button
        type="button"
        aria-label={t.t('findInPage.previous')}
        onClick={() => search.current?.step('previous')}
      >
        <Codicon name="chevron-up" />
      </button>
      <button type="button" aria-label={t.t('findInPage.next')} onClick={() => search.current?.step('next')}>
        <Codicon name="chevron-down" />
      </button>
      <button type="button" aria-label={t.t('common.close')} onClick={close}>
        <Codicon name="close" />
      </button>
    </div>
  )
}

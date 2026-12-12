/** A page's bare R shortcut must leave typing, composition and menus alone. */
import { useEffect, useRef } from 'react'

export const useRefreshShortcut = (refresh: () => void) => {
  const latest = useRef(refresh)
  latest.current = refresh
  useEffect(() => {
    const handle = (event: KeyboardEvent) => {
      if (
        event.key.toLowerCase() !== 'r' ||
        event.isComposing ||
        event.repeat ||
        event.defaultPrevented ||
        event.metaKey ||
        event.altKey ||
        event.shiftKey ||
        event.ctrlKey
      )
        return
      const target = event.target
      if (
        target instanceof HTMLElement &&
        (target.isContentEditable || target.closest('input,textarea,select,[role=textbox],[role=combobox]'))
      )
        return
      if (document.querySelector('[role=dialog],[role=alertdialog],[role=menu],[role=listbox]')) return
      event.preventDefault()
      latest.current()
    }
    window.addEventListener('keydown', handle)
    return () => window.removeEventListener('keydown', handle)
  }, [])
}

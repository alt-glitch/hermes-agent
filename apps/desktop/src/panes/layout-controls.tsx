import { useRef, useState, type ReactNode } from 'react'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { DialogFrame } from '../menus/dialogs'
import { Codicon } from '../ui/icon'
import { MIN_WIDTH, MAX_WIDTH } from './layout'
import { ZoneEditor } from './zone-editor'
import './layout.css'

// Portal sidebar tokens. Previously saved sizes outside this range survive until the next resize.
const CHAT = { min: 280, max: 380, fold: 208 }
type ResizeProps = { readonly side: 'chat'; readonly children: ReactNode } | { readonly side: 'files' }

export const ResizePane = (props: ResizeProps) => {
  const { side } = props
  const {
    workspace: { layout },
    t,
  } = useServices()
  const flipped = useStore(layout.flipped)
  const width = side === 'chat' ? layout.chatWidth : layout.fileWidth
  const current = useStore(width)
  const min = side === 'chat' ? CHAT.min : MIN_WIDTH
  const max = side === 'chat' ? CHAT.max : MAX_WIDTH
  const reset = () => width.set(side === 'files' ? 320 : 340)
  const direction = (element: HTMLElement) => {
    const left = (side === 'chat') !== flipped
    return left !== (getComputedStyle(element).direction === 'rtl') ? 1 : -1
  }
  const clamp = (size: number) => Math.min(max, Math.max(min, Math.round(size)))
  const [preview, setPreview] = useState<number | null>(null)
  const start = useRef({ x: 0, width: 0, direction: 1 })
  const dragged = (x: number) => {
    const size = start.current.width + (x - start.current.x) * start.current.direction
    return side === 'chat' && size < CHAT.fold ? 0 : clamp(size)
  }
  const divider = (
    <div
      role="separator"
      aria-label={t.t('zones.resizePanes')}
      aria-orientation="vertical"
      tabIndex={0}
      className={side === 'files' ? 'workspace-resize' : 'portal-pane-resize'}
      aria-valuemin={Math.min(min, current, preview ?? current)}
      aria-valuemax={Math.max(max, current)}
      aria-valuenow={preview ?? current}
      onKeyDown={event => {
        const sign = direction(event.currentTarget)
        const step = event.shiftKey ? 64 : 16
        if (event.key === 'Enter') {
          if (side === 'chat') layout.dockedChats.set(false)
          else reset()
        } else if (event.key === 'Home') width.set(sign === 1 ? min : max)
        else if (event.key === 'End') width.set(sign === 1 ? max : min)
        else if (event.key === 'ArrowRight') width.set(clamp(current + step * sign))
        else if (event.key === 'ArrowLeft') width.set(clamp(current - step * sign))
        else return
        event.preventDefault()
        event.stopPropagation()
      }}
      onPointerDown={event => {
        if (event.button !== 0 || !event.isPrimary) return
        const slider = event.currentTarget
        const panel = side === 'chat' ? slider.previousElementSibling : slider.parentElement
        start.current = {
          x: event.clientX,
          width: panel?.getBoundingClientRect().width ?? current,
          direction: direction(slider),
        }
        slider.setPointerCapture(event.pointerId)
      }}
      onPointerMove={event => {
        if (!event.currentTarget.hasPointerCapture(event.pointerId)) return
        const size = dragged(event.clientX)
        if (side === 'chat') setPreview(size)
        else width.set(size)
      }}
      onPointerUp={event => {
        if (side !== 'chat' || !event.currentTarget.hasPointerCapture(event.pointerId)) return
        setPreview(null)
        if (event.clientX === start.current.x) return
        const size = dragged(event.clientX)
        if (size === 0) layout.dockedChats.set(false)
        else width.set(size)
      }}
      onLostPointerCapture={() => setPreview(null)}
      onDoubleClick={reset}
    />
  )
  if (props.side === 'files') return divider
  const style = { display: 'contents', '--chat-width': (preview ?? current) + 'px' }
  return (
    <div className="portal-chat-dock" data-folding={preview === 0} style={style}>
      {props.children}
      {divider}
    </div>
  )
}

export const LayoutControls = () => {
  const {
    workspace: { layout },
    t,
  } = useServices()
  const [editor, setEditor] = useState(false)
  const [name, setName] = useState('')
  const open = useStore(layout.editing)
  const templates = useStore(layout.templates)
  const chats = useStore(layout.dockedChats)
  const tabs = useStore(layout.tabs)
  const status = useStore(layout.status)
  const flipped = useStore(layout.flipped)
  const side = useStore(layout.side)
  if (open && editor) return <ZoneEditor close={() => setEditor(false)} />
  return (
    <DialogFrame open={open} onOpenChange={layout.editing.set} title={t.t('zones.editTitle')}>
      <div className="layout-customize">
        <div className="layout-sketch" data-flipped={flipped}>
          {chats && (
            <span>
              <Codicon name="comment-discussion" />
            </span>
          )}
          <span className="layout-main" data-tabs={tabs} data-status={status}>
            <Codicon name="edit" />
          </span>
          {side && (
            <span>
              <Codicon name={side === 'files' ? 'files' : 'source-control'} />
            </span>
          )}
        </div>
        <label>
          <input type="checkbox" checked={chats} onChange={() => layout.dockedChats.set(!chats)} />
          {t.t('sidebar.sessions')}
        </label>
        <label>
          <input type="checkbox" checked={tabs} onChange={() => layout.tabs.set(!tabs)} />
          {t.t('keybinds.actions.view.toggleTabStrip')}
        </label>
        <label>
          <input type="checkbox" checked={status} onChange={() => layout.status.set(!status)} />
          {t.t('keybinds.actions.view.toggleStatusbar')}
        </label>
        <label>
          <input type="checkbox" checked={flipped} onChange={() => layout.flipped.set(!flipped)} />
          {t.t('titlebar.swapSidebarSides')}
        </label>
        <label>
          <input
            type="checkbox"
            checked={side === 'files'}
            onChange={() => layout.side.set(side === 'files' ? null : 'files')}
          />
          {t.t('rightSidebar.files')}
        </label>
        <label>
          <input
            type="checkbox"
            checked={side === 'review'}
            onChange={() => layout.side.set(side === 'review' ? null : 'review')}
          />
          {t.t('statusStack.coding.review')}
        </label>
      </div>
      <button type="button" className="app-dialog-button" onClick={() => setEditor(true)}>
        {t.t('zones.newGridLayout')}
      </button>
      <h3>{t.t('zones.templates')}</h3>
      {templates.map(item => (
        <div className="layout-template" key={item.name}>
          <button type="button" className="app-dialog-button" onClick={() => layout.apply(item.arrangement)}>
            {item.name}
          </button>
          <button
            type="button"
            aria-label={t.t('zones.deletePreset', { name: item.name })}
            onClick={() => layout.remove(item.name)}
          >
            <Codicon name="trash" />
          </button>
        </div>
      ))}
      <form
        className="layout-template"
        onSubmit={event => {
          event.preventDefault()
          if (!name.trim()) return
          layout.save(name.trim())
          setName('')
        }}
      >
        <input
          maxLength={100}
          className="app-dialog-input"
          placeholder={t.t('zones.nameLayoutPlaceholder')}
          value={name}
          onChange={event => setName(event.target.value)}
        />
        <button className="app-dialog-button" type="submit" disabled={!name.trim()}>
          {t.t('common.save')}
        </button>
      </form>
      <div className="app-dialog-footer">
        <button type="button" className="app-dialog-button" onClick={layout.reset}>
          {t.t('zones.reset')}
        </button>
        <button
          type="button"
          className="app-dialog-button"
          data-variant="primary"
          onClick={() => layout.editing.set(false)}
        >
          {t.t('common.close')}
        </button>
      </div>
    </DialogFrame>
  )
}

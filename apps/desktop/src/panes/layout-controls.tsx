import { useRef, useState } from 'react'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { DialogFrame } from '../menus/dialogs'
import { Codicon } from '../ui/icon'
import { bounded, MIN_WIDTH, MAX_WIDTH } from './layout'
import { ZoneEditor } from './zone-editor'
import './layout.css'

export const ResizePane = ({ side }: { readonly side: 'chat' | 'files' }) => {
  const {
    workspace: { layout },
    t,
  } = useServices()
  const flipped = useStore(layout.flipped)
  const width = side === 'chat' ? layout.chatWidth : layout.fileWidth
  const current = useStore(width)
  const direction = (side === 'chat') !== flipped ? 1 : -1
  const start = useRef({ x: 0, width: 0 })
  return (
    <div
      role="separator"
      aria-label={t.t('zones.resizePanes')}
      aria-orientation="vertical"
      tabIndex={0}
      className={side === 'files' ? 'workspace-resize' : t.shell + '-pane-resize'}
      aria-valuemin={MIN_WIDTH}
      aria-valuemax={MAX_WIDTH}
      aria-valuenow={current}
      onKeyDown={event => {
        if (event.key === 'ArrowRight' || event.key === 'ArrowLeft') {
          event.preventDefault()
          width.set(bounded(current + (event.key === 'ArrowRight' ? 16 : -16) * direction))
        }
      }}
      onPointerDown={event => {
        if (event.button !== 0) return
        const slider = event.currentTarget
        const panel = side === 'chat' ? slider.previousElementSibling : slider.parentElement
        start.current = { x: event.clientX, width: panel?.getBoundingClientRect().width ?? current }
        slider.setPointerCapture(event.pointerId)
      }}
      onPointerMove={event => {
        if (event.currentTarget.hasPointerCapture(event.pointerId))
          width.set(bounded(start.current.width + (event.clientX - start.current.x) * direction))
      }}
      onDoubleClick={() => width.set(side === 'files' ? 320 : t.shell === 'portal' ? 340 : 260)}
    />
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
  const chats = useStore(layout.chats)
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
          <input type="checkbox" checked={chats} onChange={() => layout.chats.set(!chats)} />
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

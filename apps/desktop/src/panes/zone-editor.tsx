import { useState, type PointerEvent } from 'react'
import { useServices } from '../app/services'
import { DialogFrame } from '../menus/dialogs'
import type { Axis } from './split'
import {
  arrangement,
  boundaries,
  canCut,
  cut,
  FULL,
  pct,
  preset,
  regions,
  resize,
  selection,
  type Rect,
  type Edge,
} from './zones'
import './zone-editor.css'

interface Point {
  readonly x: number
  readonly y: number
}
type Drag =
  | { readonly kind: 'select'; readonly start: Rect }
  | { readonly kind: 'resize'; readonly edge: Edge; readonly initial: readonly Rect[] }
// Snap to half a percent so independent cuts can line up at the same edge.
const snap = (value: number) => Math.round(value / 50) * 50
const point = (event: PointerEvent<HTMLElement>): Point => {
  const box = event.currentTarget.getBoundingClientRect()
  return {
    x: snap(((event.clientX - box.left) * FULL) / box.width),
    y: snap(((event.clientY - box.top) * FULL) / box.height),
  }
}
const within = (zones: readonly Rect[], p: Point) =>
  zones.find(zone => p.x >= zone.left && p.x < zone.right && p.y >= zone.top && p.y < zone.bottom)
const position = (p: Point, axis: Axis) => (axis === 'columns' ? p.x : p.y)

export const ZoneEditor = ({ close }: { readonly close: () => void }) => {
  const {
    t,
    workspace: { layout },
  } = useServices()
  const [zones, setZones] = useState<readonly Rect[]>(() => regions(layout.splits.get()))
  const [count, setCount] = useState(3)
  const [name, setName] = useState('')
  const [drag, setDrag] = useState<Drag | null>(null)
  const [hover, setHover] = useState<{ zone: Rect; point: Point } | null>(null)
  const [shift, setShift] = useState(false)
  const [merge, setMerge] = useState<ReturnType<typeof selection> | null>(null)
  const axis: Axis = shift ? 'rows' : 'columns'
  const update = (next: readonly Rect[]) => {
    setZones(next)
    setMerge(null)
    setHover(null)
  }
  const divide = (zone: Rect, dir: Axis, at: number) => {
    if (canCut(zone, dir, at)) update(zones.flatMap(item => (item === zone ? cut(zone, dir, at) : [item])))
  }
  const tree = arrangement(zones)
  const fallback = t.t('zones.customZoneName', { count: zones.length })
  const preview =
    hover && !merge && !drag && canCut(hover.zone, axis, position(hover.point, axis)) ? hover : null
  const choices = [
    ['columns', t.t('zones.templateColumns')],
    ['rows', t.t('zones.templateRows')],
    ['grid', t.t('zones.templateGrid')],
    ['priority', t.t('zones.templatePriority')],
  ] as const
  return (
    <DialogFrame
      open
      onOpenChange={open => {
        if (!open) close()
      }}
      title={t.t('zones.zoneEditorTitle')}
    >
      <div
        className="zone-editor"
        onKeyDown={event => setShift(event.shiftKey)}
        onKeyUp={event => setShift(event.shiftKey)}
      >
        <div className="zone-toolbar">
          <span>
            {t.t('zones.editorHintPre')}
            <kbd>⇧</kbd>
            {t.t('zones.editorHintPost')}
          </span>
          {choices.map(([key, label]) => (
            <button
              type="button"
              key={key}
              className="app-dialog-button"
              onClick={() => update(preset(key, count))}
            >
              {label}
            </button>
          ))}
          <input
            type="number"
            min={1}
            max={8}
            value={count}
            aria-label={t.t('zones.zoneCount', { count })}
            onChange={event =>
              setCount(Math.max(1, Math.min(8, Math.floor(Number(event.target.value) || 1))))
            }
          />
        </div>
        <div
          className="zone-canvas"
          onPointerDown={event => {
            if (event.button !== 0) return
            const start = within(zones, point(event))
            if (!start) return
            const target =
              event.target instanceof HTMLElement ? event.target.closest<HTMLElement>('[data-edge]') : null
            const edge = boundaries(zones)[Number(target?.dataset['edge'])]
            setMerge(null)
            setDrag(edge ? { kind: 'resize', edge, initial: zones } : { kind: 'select', start })
            event.currentTarget.setPointerCapture(event.pointerId)
          }}
          onPointerMove={event => {
            const p = point(event)
            if (drag?.kind === 'resize')
              return update(resize(drag.initial, drag.edge, position(p, drag.edge.axis)))
            const zone = within(zones, p)
            setShift(event.shiftKey)
            setHover(zone ? { zone, point: p } : null)
            if (drag?.kind === 'select')
              setMerge(zone && zone !== drag.start ? selection(zones, drag.start, zone) : null)
          }}
          onPointerUp={event => {
            const p = point(event)
            const end = within(zones, p)
            setDrag(null)
            if (!end || drag?.kind !== 'select') return
            if (end !== drag.start) setMerge(selection(zones, drag.start, end))
            else {
              const dir = event.shiftKey ? 'rows' : 'columns'
              divide(end, dir, position(p, dir))
            }
          }}
          onPointerCancel={() => {
            setDrag(null)
            setMerge(null)
          }}
          onPointerLeave={() => setHover(null)}
        >
          {zones.map((zone, index) => (
            <button
              key={index}
              className="zone-box"
              type="button"
              aria-pressed={merge?.members.has(zone) ?? false}
              style={{
                left: pct(zone.left),
                top: pct(zone.top),
                width: pct(zone.right - zone.left),
                height: pct(zone.bottom - zone.top),
              }}
              onKeyDown={event => {
                if (event.key !== 'Enter' && event.key !== ' ') return
                event.preventDefault()
                const dir = event.shiftKey ? 'rows' : 'columns'
                divide(
                  zone,
                  dir,
                  Math.round((event.shiftKey ? zone.top + zone.bottom : zone.left + zone.right) / 2),
                )
              }}
            >
              {t.t('zones.zoneTag', { index: index + 1 })}
            </button>
          ))}
          {boundaries(zones).map((edge, index) => {
            const columns = edge.axis === 'columns'
            return (
              <div
                key={index}
                tabIndex={0}
                data-edge={index}
                className="zone-edge"
                role="separator"
                aria-label={t.t('zones.resizePanes')}
                aria-valuenow={edge.position / 100}
                aria-orientation={columns ? 'vertical' : 'horizontal'}
                style={
                  columns
                    ? { left: pct(edge.position), top: pct(edge.from), height: pct(edge.to - edge.from) }
                    : { left: pct(edge.from), top: pct(edge.position), width: pct(edge.to - edge.from) }
                }
                onKeyDown={event => {
                  const more = columns ? 'ArrowRight' : 'ArrowDown'
                  const less = columns ? 'ArrowLeft' : 'ArrowUp'
                  if (event.key !== more && event.key !== less) return
                  event.preventDefault()
                  update(resize(zones, edge, edge.position + (event.key === more ? 100 : -100)))
                }}
              />
            )
          })}
          {preview && (
            <div
              className="zone-preview"
              style={
                shift
                  ? {
                      top: pct(preview.point.y),
                      left: pct(preview.zone.left),
                      width: pct(preview.zone.right - preview.zone.left),
                      height: 2,
                    }
                  : {
                      top: pct(preview.zone.top),
                      left: pct(preview.point.x),
                      width: 2,
                      height: pct(preview.zone.bottom - preview.zone.top),
                    }
              }
            />
          )}
        </div>
        <div className="zone-toolbar">
          <span>{t.t('zones.zoneCount', { count: zones.length })}</span>
          {merge && (
            <button
              className="app-dialog-button"
              data-variant="primary"
              type="button"
              onClick={() => update(merge.merged)}
            >
              {t.t('zones.mergeZones', { count: merge.members.size })}
            </button>
          )}
          {tree === undefined && <span role="alert">{t.t('zones.notExpressible')}</span>}
          <input
            className="app-dialog-input"
            maxLength={100}
            placeholder={t.t('zones.layoutNamePlaceholder', { fallback })}
            value={name}
            onChange={event => setName(event.target.value)}
          />
          <button className="app-dialog-button" type="button" onClick={close}>
            {t.t('common.cancel')}
          </button>
          <button
            className="app-dialog-button"
            data-variant="primary"
            type="button"
            disabled={tree === undefined}
            onClick={() => {
              if (tree === undefined) return
              layout.splits.set(tree)
              layout.save(name.trim() || fallback)
              layout.editing.set(false)
              close()
            }}
          >
            {t.t('zones.saveApply')}
          </button>
        </div>
      </div>
    </DialogFrame>
  )
}

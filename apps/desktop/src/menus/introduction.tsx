/** Reopen a guide from Notifications without replacing the focused conversation. */
import { useServices } from '../app/services'
import { places, renames } from '../app/places'
import { emptyDraft, insertText } from '../composer/draft'
import { Codicon } from '../ui/icon'
import { DialogFrame } from './dialogs'
import './introduction.css'

export type Guide = 'rename' | 'first-time' | 'check-in'

interface Place {
  readonly glyph: string
  readonly name: string
  readonly line: string
  readonly run: () => void
}

export const Introduction = ({
  guide,
  show,
  answer,
}: {
  readonly guide: Guide
  readonly show: (next: Guide | null) => void
  readonly answer: () => void
}) => {
  const services = useServices()
  const { t, workspace, navigate } = services
  // Keep the user's draft intact. The suggested task waits for their input.
  const tryTask = (task: string) => {
    const tabs = workspace.tabs
    tabs.startIn(tabs.active.get().profile, null)
    tabs.active.get().buffer.edit(insertText(emptyDraft, 0, task))
  }
  const destinations = places(t)
  const tour = ['chats', 'agents', 'routines', 'connections'] as const
  const rows: readonly Place[] =
    guide === 'rename'
      ? renames.map(([previous, key]) => ({
          glyph: destinations[key].glyph,
          run: () => destinations[key].open(services),
          name: t.t('features.discovery.renameSplash.renamed', {
            classic: t.t(`features.discovery.classicNames.${previous}`),
            current: destinations[key].name,
          }),
          line: t.t(`features.discovery.renameSplash.lines.${key}`),
        }))
      : guide === 'first-time'
        ? tour.map(key => ({
            glyph: destinations[key].glyph,
            run: () => destinations[key].open(services),
            name: destinations[key].name,
            line: t.t(`features.firstTime.splash.lines.${key}.example`),
          }))
        : [
            {
              glyph: 'file-media',
              name: t.t('features.firstTime.checkIn.video'),
              line: t.t('features.firstTime.checkIn.videoLine'),
              run: () => tryTask(t.t('features.firstTime.checkIn.video')),
            },
            {
              glyph: 'clock',
              name: t.t('features.firstTime.checkIn.weekly'),
              line: t.t('features.firstTime.checkIn.weeklyLine'),
              run: () => tryTask(t.t('features.firstTime.checkIn.weekly')),
            },
            {
              glyph: 'sparkle',
              name: t.t('features.firstTime.checkIn.tour'),
              line: t.t('features.firstTime.checkIn.tourLine'),
              run: () => show('first-time'),
            },
          ]
  const section =
    guide === 'rename'
      ? 'features.discovery.renameSplash'
      : guide === 'first-time'
        ? 'features.firstTime.splash'
        : 'features.firstTime.checkIn'
  const close = () => show(null)
  return (
    <DialogFrame
      open
      title={t.t(`${section}.title`)}
      description={t.t(`${section}.subtitle`)}
      onOpenChange={open => {
        if (!open) close()
      }}
    >
      <div className="introduction" data-guide={guide}>
        {rows.map(place => (
          <button
            key={place.glyph}
            type="button"
            onClick={() => {
              close()
              place.run()
            }}
          >
            <Codicon name={place.glyph} />
            <span>
              <strong>{place.name}</strong>
              {place.line}
            </span>
            <Codicon name="chevron-right" />
          </button>
        ))}
      </div>
      <div className="app-dialog-footer">
        {guide === 'check-in' ? (
          <>
            <button type="button" className="app-dialog-button" onClick={close}>
              {t.t('features.firstTime.checkIn.dismiss')}
            </button>
            {(['couldBeBetter', 'goingWell'] as const).map(choice => (
              <button
                type="button"
                className="app-dialog-button"
                data-variant={choice === 'goingWell' ? 'primary' : undefined}
                key={choice}
                onClick={answer}
              >
                {t.t(`features.firstTime.checkIn.${choice}`)}
              </button>
            ))}
          </>
        ) : (
          <>
            <button
              type="button"
              className="app-dialog-button"
              onClick={() => {
                close()
                navigate({ kind: 'page', page: 'settings', query: { tab: 'config:appearance' } })
              }}
            >
              {t.t('features.firstTime.splash.style.action')}
            </button>
            <button type="button" className="app-dialog-button" data-variant="primary" onClick={close}>
              {t.t(
                guide === 'rename'
                  ? 'features.discovery.renameSplash.done'
                  : 'features.firstTime.splash.start',
              )}
            </button>
          </>
        )}
      </div>
    </DialogFrame>
  )
}

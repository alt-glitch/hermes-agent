/** The check-in ("How's Hermes going so far?") from Notifications: two suggested tasks that wait in a
 *  new chat's composer without replacing the focused draft, and the tour (the welcome splash again). */
import { useServices } from '../app/services'
import { emptyDraft, insertText } from '../composer/draft'
import { Codicon } from '../ui/icon'
import { DialogFrame } from './dialogs'
import './introduction.css'

interface Place {
  readonly glyph: string
  readonly name: string
  readonly line: string
  readonly run: () => void
}

export const Introduction = ({
  close,
  tour,
  answer,
}: {
  readonly close: () => void
  readonly tour: () => void
  readonly answer: () => void
}) => {
  const { t, workspace } = useServices()
  // Keep the user's draft intact. The suggested task waits for their input.
  const tryTask = (task: string) => {
    const tabs = workspace.tabs
    tabs.startIn(tabs.active.get().profile, null)
    tabs.active.get().buffer.edit(insertText(emptyDraft, 0, task))
  }
  const rows: readonly Place[] = [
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
      run: tour,
    },
  ]
  return (
    <DialogFrame
      open
      title={t.t('features.firstTime.checkIn.title')}
      description={t.t('features.firstTime.checkIn.subtitle')}
      onOpenChange={open => {
        if (!open) close()
      }}
    >
      <div className="introduction" data-guide="check-in">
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
      </div>
    </DialogFrame>
  )
}

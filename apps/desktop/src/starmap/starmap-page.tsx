/**
 * The memory graph: what the agent has learned (skills, memories) on a radial time axis. The wire
 * has no graph read yet (waiting on rpc), so the page draws main's empty state.
 */

import { useServices } from '../app/services'
import { OverlayFrame } from '../overlay/frame'
import { PanelEmpty, PanelHeader } from '../overlay/panel'

export const StarmapPage = () => {
  const { t } = useServices()
  return (
    <OverlayFrame closeLabel={t.t('starmap.close')}>
      <div className="panel">
        <PanelHeader hideInClassic title={t.t('starmap.title')} />
        <PanelEmpty
          description={t.t('starmap.emptyDesc')}
          icon="lightbulb"
          title={t.t('starmap.emptyTitle')}
        />
      </div>
    </OverlayFrame>
  )
}

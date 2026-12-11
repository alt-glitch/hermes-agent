/**
 * Agents: the spawn tree, the live subagents a turn delegated to and their progress. The wire
 * carries no subagent events yet (waiting on rpc), so the page shows main's empty state: nothing
 * is running that it could draw.
 */

import { useServices } from '../app/services'
import { OverlayFrame } from '../overlay/frame'
import { PanelEmpty, PanelHeader } from '../overlay/panel'

export const AgentsPage = () => {
  const { t } = useServices()
  return (
    <OverlayFrame closeLabel={t.t('agents.close')}>
      <div className="panel">
        <PanelHeader hideInClassic subtitle={t.t('agents.subtitle')} title={t.t('agents.title')} />
        <PanelEmpty description={t.t('agents.emptyDesc')} icon="hubot" title={t.t('agents.emptyTitle')} />
      </div>
    </OverlayFrame>
  )
}

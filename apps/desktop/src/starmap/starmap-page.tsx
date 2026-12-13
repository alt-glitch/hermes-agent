/**
 * The memory graph: what the agent of the current chat's profile has learned (skills, memories) on a
 * radial time axis. The graph is read when the page opens and again after an edit; a profile switch
 * reads the new profile's and drops whatever the old one had open, and a reply for a profile the page
 * has left never lands (main 91429bee05). An empty graph draws main's empty state; so does a backend
 * too old to offer the read. A pasted share code shows that map instead until "Back to my map" or the
 * next read.
 */

import { RpcError } from '@hermes/wire'
import { useCallback, useEffect, useMemo, useState } from 'react'

import { useChatProfile } from '../app/chat-profile'
import { useServices } from '../app/services'
import { createResource } from '../core/latest'
import { useStore } from '../core/react'
import { OverlayFrame } from '../overlay/frame'
import { PanelEmpty, PanelHeader } from '../overlay/panel'
import { fromWire, type StarGraph, withoutNode } from './graph'
import type { DecodedMap } from './share-code'
import { StarMap } from './star-map'
import './starmap.css'

const NOTHING: StarGraph = { nodes: [], edges: [], memory: [] }

/** A backend without the read (an older remote) has nothing to show, which is not a failure. */
const unoffered = (error: unknown): boolean =>
  error instanceof RpcError && (error.kind === 'method_not_found' || error.kind === 'unsupported')

export const StarmapPage = () => {
  const { backends, t } = useServices()
  const profile = useChatProfile()
  const read = useMemo(
    () =>
      createResource<StarGraph>(async scope => {
        try {
          return fromWire(await (await backends.client(scope)).call('learning.graph', {}))
        } catch (error) {
          if (unoffered(error)) return NOTHING
          throw error
        }
      }),
    [backends],
  )
  const state = useStore(read.state)
  const reload = useCallback(() => void read.load(profile), [read, profile])
  useEffect(reload, [reload])

  const graph = state.scope === profile ? state.value : null
  const [removed, setRemoved] = useState<ReadonlySet<string>>(new Set())
  const [imported, setImported] = useState<DecodedMap | null>(null)
  // A fresh read replaces whatever was shown in its place.
  useEffect(() => {
    setRemoved(new Set())
    setImported(null)
  }, [graph])

  const mine = useMemo(
    () => (graph === null ? null : [...removed].reduce((left, id) => withoutNode(left, id), graph)),
    [graph, removed],
  )
  const shown = imported ?? mine
  const client = useCallback(() => backends.client(profile), [backends, profile])
  const remove = useCallback((id: string) => {
    setRemoved(current => new Set([...current, id]))
    return () =>
      setRemoved(current => {
        const next = new Set(current)
        next.delete(id)
        return next
      })
  }, [])

  return (
    <OverlayFrame closeLabel={t.t('starmap.close')}>
      <div className="panel">
        <PanelHeader hideInClassic title={t.t('starmap.title')} />
        {state.status === 'failed' && state.scope === profile && imported === null ? (
          <PanelEmpty
            description={state.error instanceof Error ? state.error.message : String(state.error)}
            icon="warning"
            title={t.t('starmap.loadFailed')}
          />
        ) : shown === null ? (
          <div
            aria-label={t.t('starmap.loading')}
            className="grid min-h-0 flex-1 place-items-center"
            role="status"
          />
        ) : shown.nodes.length === 0 && imported === null ? (
          <PanelEmpty
            description={t.t('starmap.emptyDesc')}
            icon="lightbulb"
            title={t.t('starmap.emptyTitle')}
          />
        ) : (
          <StarMap
            client={client}
            graph={shown}
            imported={imported !== null}
            key={profile}
            onChanged={reload}
            onImport={setImported}
            onRemoving={remove}
            onReset={() => setImported(null)}
          />
        )}
      </div>
    </OverlayFrame>
  )
}

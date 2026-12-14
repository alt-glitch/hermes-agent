/** The features main shipped as bundled desktop plugins, each with its switch (main listed Agents and Kanban among
 *  the desktop plugins in the same catalogue, with an off switch; the choice is this machine's). */
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { Switch } from '../ui/switch'
import { BUILT_IN_FEATURES, type BuiltInFeature } from './decisions'

// Radio has no build in this version yet; its stored choice is kept for when it does.
const SHOWN: readonly BuiltInFeature[] = ['hermes-bots', 'kanban']

export const BuiltInFeatures = ({ needle }: { readonly needle: string }) => {
  const { features } = useServices()
  const active = useStore(features.state)
  const rows = SHOWN.filter(id =>
    `${id} ${BUILT_IN_FEATURES[id].name} ${BUILT_IN_FEATURES[id].description}`.toLowerCase().includes(needle),
  )
  if (!rows.length) return null
  return (
    <div className="grid gap-2" data-built-in-features>
      {rows.map(id => (
        <article className="cap-card" data-desktop-plugin={id} key={id}>
          <div className="flex items-center gap-2">
            <strong>{BUILT_IN_FEATURES[id].name}</strong>
            <Switch
              aria-label={BUILT_IN_FEATURES[id].name}
              checked={active[id]}
              className="ms-auto"
              onCheckedChange={on => features.set(id, on)}
              size="xs"
            />
          </div>
          <p className="text-xs text-muted-foreground">{BUILT_IN_FEATURES[id].description}</p>
        </article>
      ))}
    </div>
  )
}

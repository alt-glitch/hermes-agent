import { useEffect, useLayoutEffect, useRef } from 'react'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { Button } from '../ui/button'
import type { Slot } from './messages'

export const PluginRuntime = () => {
  const { desktopPlugins } = useServices()
  useEffect(() => desktopPlugins.start(), [desktopPlugins])
  return null
}

const Surface = ({ id, slot }: { id: string; slot: Slot }) => {
  const node = useRef<HTMLDivElement>(null)
  const { desktopPlugins } = useServices()
  useLayoutEffect(() => {
    return node.current ? desktopPlugins.mount(id, slot, node.current) : undefined
  }, [desktopPlugins, id, slot])
  return (
    <div
      ref={node}
      data-extension={id}
      data-view={slot.id}
      style={slot.kind === 'status' ? { width: 82, height: 20 } : { flex: 1, minHeight: 0 }}
    />
  )
}

export const PluginStatus = () => {
  const { desktopPlugins } = useServices()
  const entries = useStore(desktopPlugins.state, state => state.plugins)
  return (
    <>
      {entries.map(row => {
        const slot = row.slots.find(item => item.kind === 'status')
        return slot ? <Surface key={row.id} id={row.id} slot={slot} /> : null
      })}
    </>
  )
}

export const PluginPage = ({ path }: { path: string }) => {
  const { desktopPlugins, navigate, t } = useServices()
  const inventory = useStore(desktopPlugins.state)
  const [, , id, view] = path.split('/')
  const row = inventory.plugins.find(plugin => plugin.id === id)
  const pages = row?.slots.filter(slot => slot.kind === 'settings' || slot.kind === 'route') ?? []
  const slot = pages.find(item => item.id === view)
  return (
    <section className="flex h-full min-h-0 flex-col gap-3 p-4" aria-label={row?.name ?? id}>
      <header className="flex flex-wrap items-center gap-3 text-sm">
        <Button
          variant="outline"
          onClick={() => navigate({ kind: 'page', page: 'capabilities', query: { tab: 'plugins' } })}
        >
          {t.t('skills.tabPlugins')}
        </Button>
        <strong>{row?.name ?? id}</strong>
        {pages.map(item => (
          <Button
            key={item.id}
            variant={item.id === view ? 'default' : 'ghost'}
            onClick={() => navigate({ kind: 'extension', path: '/plugins/' + id + '/' + item.id })}
          >
            {item.title}
          </Button>
        ))}
      </header>
      {row && slot ? (
        <Surface id={row.id} slot={slot} />
      ) : (
        <p role="status">
          {inventory.pending || row?.state === 'loading'
            ? t.t('skills.loading')
            : row?.problem ||
              'This desktop plugin is unavailable. Check its status and permissions in Plugins.'}
        </p>
      )}
    </section>
  )
}

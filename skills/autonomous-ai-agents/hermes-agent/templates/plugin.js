/**
 * Save as $HERMES_HOME/desktop-plugins/my-plugin/plugin.js on the desktop
 * computer. Open Settings → Plugins → Desktop plugins. Choose Reload desktop
 * plugins, Review code, then Enable this version. Try Record walk in the
 * command palette. The app asks for another review after edits.
 */
import { atom, host, ListRow, Tip, ToggleRow, useValue } from '@hermes/plugin-sdk'
import { jsx, jsxs } from 'react/jsx-runtime'

export default {
  id: 'my-plugin',
  name: 'Walk journal',
  register(ctx) {
    const count = atom(ctx.storage.get('count', 0))
    const compact = atom(ctx.storage.get('compact', false))

    function record() {
      count.set(count.get() + 1)
      ctx.storage.set('count', count.get())
    }

    function Chip() {
      const total = useValue(count)
      const short = useValue(compact)
      return jsx(Tip, {
        label: 'Walks recorded',
        children: jsx('span', { children: short ? String(total) : 'Walks ' + total }),
      })
    }

    function Journal() {
      const gateway = useValue(host.state.gateway)
      return jsxs('main', {
        children: [
          jsx(ListRow, { title: 'Walk journal', description: 'Gateway ' + gateway, action: jsx(Chip, {}) }),
          jsx('button', { type: 'button', onClick: record, children: 'Record walk' }),
        ],
      })
    }

    function Preferences() {
      return jsx(ToggleRow, {
        label: 'Compact counter',
        checked: useValue(compact),
        onChange(value) {
          compact.set(value)
          ctx.storage.set('compact', value)
        },
      })
    }

    ctx.registerMany([
      { id: 'count', area: 'statusBar.right', render: Chip },
      { id: 'journal', area: 'routes', data: { path: '/journal', label: 'Walk journal' }, render: Journal },
      { id: 'record', area: 'palette', data: { label: 'Record walk', run: record } },
    ])
    ctx.registerSettingsPage({ id: 'settings', title: 'Walk preferences', render: Preferences })
  },
}

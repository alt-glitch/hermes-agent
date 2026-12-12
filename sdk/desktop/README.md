# Desktop plugin SDK

A desktop plugin contributes views and commands to one local Hermes window.
It lives in `$HERMES_HOME/desktop-plugins/<id>/plugin.js`. Switching agents
or connecting a remote gateway keeps the local plugin and its preferences.
Agent tools and platform adapters belong to the [Python SDK](../python/README.md).

## Try a plugin

Create the directory `desktop-plugins/walks` under your Hermes home. Save
this plain ES module as `plugin.js` inside that directory.

```js
import { atom, useValue } from '@hermes/plugin-sdk'
import { jsx } from 'react/jsx-runtime'

export default {
  id: 'walks',
  name: 'Walk journal',
  register(ctx) {
    const total = atom(ctx.storage.get('walks', 0))
    function record() {
      total.set(total.get() + 1)
      ctx.storage.set('walks', total.get())
    }
    function Count() {
      return jsx('span', { children: 'Walks ' + useValue(total) })
    }
    ctx.registerMany([
      { id: 'count', area: 'statusBar.right', render: Count },
      { id: 'record', area: 'palette', data: { label: 'Record walk', run: record } },
      {
        id: 'journal',
        area: 'routes',
        data: { path: '/journal', label: 'Walk journal' },
        render: () => jsx('button', { onClick: record, children: jsx(Count, {}) }),
      },
    ])
  },
}
```

1. Open **Settings → Plugins → Desktop plugins**. The same controls appear
   under **Capabilities → Plugins** or **Hermes Market → Plugins**.
2. Choose **Reload desktop plugins**, then **Review code**. Check the file
   and its SHA-256 digest before choosing **Enable this version**.
3. Open the command palette and choose **Record walk**. The status chip
   updates. Open **Walk journal** from the palette or the plugin card.
   The page has a stable route at `#/plugins/walks/journal`.
4. Edit the module. Hermes watches this folder and stops changed code until
   reviewed. **Disable** removes active contributions and forgets consent.
   **Uninstall desktop plugin** asks before moving a standalone plugin's
   folder to the trash. For a linked checkout it removes the link. Settings
   are retained. Restoring a removed plugin requires a fresh review.

## Contract

The [typed SDK](../../apps/desktop/src/plugins/sdk.tsx) defines the public
context and contribution shapes. Each plugin runs in an opaque, offline frame
with its own React instance. Use plain ESM or bundle to one ESM file with
`@hermes/plugin-sdk`, `react` and `react/jsx-runtime` left external. A raw
module must use `jsx()` calls or `React.createElement()` because there is no
compiler at runtime.

- Export a default object with `id`, `name` and `register(ctx)`. The ID
  matches its folder name. Use at most 96 ASCII letters, digits, dots,
  underscores and dashes, beginning with a letter or digit.
- Register pages with `area: 'routes'`, status content with
  `area: 'statusBar.right'` or `'statusBar.left'`, and palette commands
  with `area: 'palette'`. Keep the chip compact. The app uses a shared
  status location and displays the first status contribution.
- Add settings via `ctx.registerSettingsPage({ id, title, render, children })`.
  Child pages have the same first three fields. All pages under one plugin
  share an ID namespace. Settings and route views open at
  `#/plugins/<plugin-id>/<page-id>`. The plugin's own frame moves from its
  chip to its page and back. Keep shared state outside individual components.
- `atom(value)` provides `get()`, `set(value)` and `subscribe(fn)`.
  Read an atom with the React hook `useValue(atom)`. Read primary gateway
  status with `useValue(host.state.gateway)`, either `open` or `closed`.
- Store JSON values with `ctx.storage.set(key, value)`, read with
  `ctx.storage.get(key, fallback)` and remove with `ctx.storage.remove(key)`.
  The local app stores the plugin's record in its UI preferences, with a
  256 KiB character limit. Keep credentials out of these values.
- Registration functions return disposers. Use `ctx.setTimeout`,
  `ctx.setInterval`, `ctx.addEventListener(target, type, listener, options)`
  and `ctx.onDispose` to tie work to the frame. The two-argument form
  `ctx.addEventListener(type, listener)` listens on the plugin's window.
  `ctx.source` identifies the plugin as `plugin:<id>`.
  Settings written during registration are saved only after it succeeds.
  A registration failure or a ten-second timeout surfaces on the plugin card.
  Reload, disable and window closure tear down the frame. Persist changes
  when they happen, since final cleanup cannot be guaranteed after a crash.

## Migrating earlier plugins

Standalone local ESM plugins can keep their IDs, React imports and supported
registration calls. For a package with both agent and desktop code, install
the agent port separately and copy the reviewed desktop file into the
app-level directory. The renderer reads only this directory.

Replace private renderer imports with the SDK. Move docked pane content
to a registered page. Use the frame's own styles and SDK components
(`Tip`, `ListRow`, `ToggleRow`, `SegmentedControl`). The frame has no
Electron preload, parent DOM, remote modules or unrestricted navigation.
Code that needs filesystem, network, host API or model access belongs in a
separately reviewed agent plugin. Unsupported imports and registration
areas produce a visible error. Existing global CSS, arbitrary RPC calls and
script injection into browser previews are outside this interface.

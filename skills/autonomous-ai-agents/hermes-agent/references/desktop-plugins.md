# Desktop plugins

Use a local desktop plugin to add a page, status chip, settings view or command
to Hermes. Each module runs in its own offline frame. For model tools,
terminal commands or chat-platform integrations, use the Python plugin SDK.

## Start with a working module

1. Open **Settings → Plugins → Desktop plugins** in the desktop app.
   Copy the displayed directory path. The desktop computer owns this directory
   even when connected to a remote agent.
2. Start with `templates/plugin.js` from this skill. Save it as
   `$HERMES_HOME/desktop-plugins/my-plugin/plugin.js`. The folder name must
   match the module's default export ID. Choose a new ID before installing
   alongside another plugin.
3. Choose **Reload desktop plugins**. The same command is available from the
   command palette. Inspect the module and SHA-256 digest in **Review code**.
   Ask the user to review and enable the version they trust. Never write an
   approval preference for them.
4. Open the command palette and choose **Record walk**. Its status chip
   updates. Open **Walk journal** from the palette or plugin card. Change
   **Walk preferences** and return to the chat to check the chip. Restart
   the app to verify the saved count.
5. Hermes watches the file. After an edit, review the new version.
   **Disable** stops the plugin and clears approval. **Uninstall desktop
   plugin** asks before moving a standalone plugin's folder to the trash.
   For linked checkouts it removes the link. Settings are retained.

## Module contract

- Write a single ECMAScript module. It needs a default object with `id`,
  `name` and `register(ctx)`. Registration can be asynchronous and has ten
  seconds to complete. Use ASCII letters, digits, dots, underscores and
  dashes for IDs, starting with a letter or digit, up to 96 characters.
- The available imports are `@hermes/plugin-sdk`, `react` and
  `react/jsx-runtime`. If compiling JSX, leave these imports external and
  bundle everything else into one JavaScript file. Plain modules can call
  `jsx()` and `jsxs()` directly. Use styles inside the frame.
- Register a page with `ctx.register({ id, area: 'routes', data: { path,
  label }, render })`. Its stable route is
  `#/plugins/<plugin-id>/<page-id>`. Register a command with
  `ctx.register({ id, area: 'palette', data: { label, run } })`. The host
  adds commands and pages under the plugin name in the palette.
- Use `ctx.registerSettingsPage({ id, title, render, children })`. Children
  are settings subpages with `id`, `title` and `render`. Page IDs must be
  unique within the plugin across both page types.
- A compact `statusBar.right` or `statusBar.left` contribution has `id`,
  `area` and `render`. Both shells offer one status location for the first
  such item. The frame moves between the status bar and the open view.
  Keep shared state in `register()` so a view change preserves it.
- Read the desktop gateway state with `useValue(host.state.gateway)`.
  Use `atom(initial)` with `.get()`, `.set(value)` and `useValue(atom)`.
  The SDK supplies `ListRow`, `ToggleRow`, `Tip` and `SegmentedControl`.
- Write JSON values through `ctx.storage.set(key, value)`, read via
  `ctx.storage.get(key, fallback)` and clear via `ctx.storage.remove(key)`.
  The app persists up to 262,144 UTF-16 code units per plugin settings record.
  Keep credentials and sensitive data out of it.
- Use `ctx.setTimeout`, `ctx.setInterval`,
  `ctx.addEventListener(target, type, listener, options)` and `ctx.onDispose` to
  manage subscriptions. Save changes promptly in case the app exits before
  a callback can run.

## Migrating and troubleshooting

For earlier unified packages, port the desktop module separately and place
its reviewed file in the app directory. Replace private renderer imports,
docked panels, custom shell locations and direct RPC calls with supported
views and commands. Privileged work belongs in separately reviewed agent
plugins. The desktop frame has no Electron bridge or arbitrary navigation.

The expanded **Desktop plugins** list reports missing files, ID mismatches,
unsupported contributions, import errors and timeouts. A failed module
can be edited and loaded again. When enabling after a stale review, use
**Reload desktop plugins**, inspect the current file and confirm the new
version. Review a fresh digest after every change.

In a source checkout, see `sdk/desktop/README.md` and the public types in
`apps/desktop/src/plugins/sdk.tsx`.

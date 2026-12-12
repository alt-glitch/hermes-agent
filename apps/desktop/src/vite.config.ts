/**
 * The renderer's build, as `main` builds its renderer: Vite, React through `@vitejs/plugin-react`,
 * the React Compiler as a Babel pass, Tailwind through its Vite plugin. `entry/index.html` (the app window) goes to
 * `apps/desktop/dist/renderer/` with relative asset paths, because main loads it from `file://`.
 *
 *   vite build --config src/vite.config.ts               the app
 *   vite build --config src/vite.config.ts --mode judge  also `judge.html`, into `dist/renderer-judge/`
 */

import { fileURLToPath } from 'node:url'

import babel from '@rolldown/plugin-babel'
import tailwindcss from '@tailwindcss/vite'
import react, { reactCompilerPreset } from '@vitejs/plugin-react'
import { build, defineConfig, type Plugin } from 'vite'

const at = (path: string): string => fileURLToPath(new URL(path, import.meta.url))

/** An opaque-origin iframe cannot read the app's files. Bundle its small SDK and
 * private React instance into a self-contained script, loaded only on activation. */
function pluginFrame(): Plugin {
  const key = 'virtual:desktop-plugin-frame'
  return {
    name: 'desktop-plugin-frame',
    resolveId: id => (id === key ? '\0' + key : undefined),
    async load(id) {
      if (id !== '\0' + key) return
      const result = await build({
        configFile: false,
        root: at('./plugins'),
        publicDir: false,
        define: { 'process.env.NODE_ENV': '"production"' },
        build: {
          write: false,
          lib: { entry: at('./plugins/frame.tsx'), formats: ['iife'], name: 'HermesPluginFrame' },
        },
      })
      const built = Array.isArray(result) ? result[0] : result
      const chunk = built && 'output' in built ? built.output[0] : undefined
      if (chunk?.type !== 'chunk') throw new Error('Missing desktop plugin frame')
      return 'export default ' + JSON.stringify(chunk.code)
    },
  }
}

export default defineConfig(({ mode }) => {
  const judge = mode === 'judge'
  return {
    root: at('./entry'),
    base: './',
    plugins: [react(), babel({ presets: [reactCompilerPreset()] }), tailwindcss(), pluginFrame()],
    // An empty PostCSS config stops Vite looking for one in the directories above the checkout.
    css: { postcss: { plugins: [] } },
    build: {
      outDir: at(judge ? '../dist/renderer-judge' : '../dist/renderer'),
      emptyOutDir: true,
      // Chunks load from the app's own disk, never over a network: one locale catalog is ~500 kB.
      chunkSizeWarningLimit: 4096,
      rolldownOptions: {
        input: judge
          ? { index: at('./entry/index.html'), judge: at('./entry/judge.html') }
          : { index: at('./entry/index.html') },
      },
    },
  }
})

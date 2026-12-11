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
import { defineConfig } from 'vite'

const at = (path: string): string => fileURLToPath(new URL(path, import.meta.url))

export default defineConfig(({ mode }) => {
  const judge = mode === 'judge'
  return {
    root: at('./entry'),
    base: './',
    plugins: [react(), babel({ presets: [reactCompilerPreset()] }), tailwindcss()],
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

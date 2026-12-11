/** Types `window.hermes` for the renderer: `import type {} from '@hermes/desktop-ipc/window'`. */

import type { Bridge } from './bridge.ts'

declare global {
  interface Window {
    readonly hermes: Bridge
  }
}

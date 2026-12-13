/** The part of Tauri's injected API (`app.withGlobalTauri`) the Setup window uses. */
/** Streams values from a command as they come; the callback is given at construction. */
type TauriChannel<T> = object & { readonly __message?: T }

interface Window {
  readonly __TAURI__: {
    readonly core: {
      invoke<T>(command: string, args?: object): Promise<T>
      Channel: new <T>(onmessage: (message: T) => void) => TauriChannel<T>
    }
  }
}

/** Executed on the Web Audio rendering thread. AudioContext selects the model's
 * sample rate, so this processor only frames and quantizes mono input. */
declare class AudioWorkletProcessor {
  readonly port: MessagePort
}
declare function registerProcessor(name: string, processor: typeof Frames): void

class Frames extends AudioWorkletProcessor {
  private frame: DataView<ArrayBuffer>
  private offset = 0
  private ended = false

  constructor({ processorOptions }: { processorOptions: { length: number } }) {
    super()
    this.frame = new DataView(new ArrayBuffer(processorOptions.length * 2))
    this.port.addEventListener('message', () => {
      this.ended = true
      if (this.offset) this.port.postMessage(this.frame.buffer.slice(0, this.offset), [])
      this.port.postMessage(null, [])
    })
    this.port.start()
  }

  process(inputs: Float32Array[][]): boolean {
    if (this.ended) return false
    const channel = inputs[0]?.[0]
    if (channel) {
      for (const sample of channel) {
        this.frame.setInt16(this.offset, Math.max(-32768, Math.min(32767, Math.round(sample * 32768))), true)
        this.offset += 2
        if (this.offset === this.frame.byteLength) {
          const buffer = this.frame.buffer
          this.frame = new DataView(new ArrayBuffer(this.offset))
          this.offset = 0
          this.port.postMessage(buffer, [buffer])
        }
      }
    }
    return true
  }
}

registerProcessor('hermes-pcm', Frames)

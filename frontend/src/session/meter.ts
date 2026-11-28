/**
 * Loudness of the doctor's microphone and of the patient's voice, so the orb can move with them.
 * Only used in orb view; in chat view nothing is routed through here, so playback is untouched.
 */
export class AudioMeter {
  private ctx: AudioContext | null = null
  private input: AnalyserNode | null = null
  private output: AnalyserNode | null = null
  private stream: MediaStream | null = null
  private buffer = new Float32Array(1024)

  /** Call from a click or key press: browsers only start audio processing after the user interacts. */
  unlock() {
    try {
      this.ctx ??= new AudioContext()
      if (this.ctx.state === 'suspended') void this.ctx.resume()
    } catch {
      this.ctx = null // no Web Audio: the orb falls back to its CSS animation
    }
  }

  /** The doctor's microphone (not played back). */
  attachStream(stream: MediaStream) {
    if (!this.ctx || (this.input && this.stream === stream)) return // already measuring this microphone
    this.stream = stream
    try {
      this.input = this.ctx.createAnalyser()
      this.input.fftSize = 1024
      this.ctx.createMediaStreamSource(stream).connect(this.input)
    } catch {
      this.input = null
    }
  }

  /** One piece of the patient's voice. Only when audio processing is running, or the piece would be silent. */
  attachElement(audio: HTMLAudioElement) {
    if (!this.ctx || this.ctx.state !== 'running') return
    try {
      const analyser = this.ctx.createAnalyser()
      analyser.fftSize = 1024
      const source = this.ctx.createMediaElementSource(audio)
      source.connect(analyser)
      analyser.connect(this.ctx.destination)
      this.output = analyser
    } catch {
      // already routed or not allowed: it still plays normally
    }
  }

  /** 0..1 loudness right now, of the microphone or of the patient. */
  level(which: 'input' | 'output'): number {
    const analyser = which === 'input' ? this.input : this.output
    if (!analyser) return 0
    analyser.getFloatTimeDomainData(this.buffer)
    let sum = 0
    for (const v of this.buffer) sum += v * v
    return Math.min(1, Math.sqrt(sum / this.buffer.length) * 4)
  }

  get live(): boolean {
    return this.ctx?.state === 'running'
  }
}

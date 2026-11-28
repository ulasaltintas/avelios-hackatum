/**
 * Talking to the patient: push-to-talk recording, ElevenLabs transcription and the patient's spoken reply.
 * All ElevenLabs calls go through our server (/api/voice/*), so the API key never reaches the browser.
 */

const MIN_RECORDING_MS = 400 // shorter presses are treated as accidental
const SILENCE_PEAK = 0.02 // recordings whose loudest sample stays below this are treated as silence

export type Recording = { blob: Blob; ms: number; silent: boolean }

/** Microphone recorder. The mic permission is asked once and the stream is reused for every recording. */
export class Recorder {
  private stream: MediaStream | null = null
  private analyser: AnalyserNode | null = null
  private audioCtx: AudioContext | null = null
  private recorder: MediaRecorder | null = null
  private chunks: Blob[] = []
  private startedAt = 0
  private peak = 0
  private meter = 0

  async start() {
    if (!this.stream) {
      try {
        this.stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } })
      } catch {
        throw new Error('Microphone access was blocked. Allow the microphone for this page and press Talk again.')
      }
      this.audioCtx = new AudioContext()
      this.analyser = this.audioCtx.createAnalyser()
      this.audioCtx.createMediaStreamSource(this.stream).connect(this.analyser)
    }
    this.chunks = []
    this.peak = 0
    this.startedAt = Date.now()
    this.recorder = new MediaRecorder(this.stream)
    this.recorder.ondataavailable = (e) => e.data.size && this.chunks.push(e.data)
    this.recorder.start()
    const samples = new Float32Array(this.analyser!.fftSize)
    this.meter = window.setInterval(() => {
      this.analyser!.getFloatTimeDomainData(samples)
      for (const s of samples) this.peak = Math.max(this.peak, Math.abs(s))
    }, 50)
  }

  stop(): Promise<Recording> {
    const recorder = this.recorder
    clearInterval(this.meter)
    return new Promise((resolve) => {
      if (!recorder || recorder.state === 'inactive') return resolve({ blob: new Blob(), ms: 0, silent: true })
      recorder.onstop = () => {
        const ms = Date.now() - this.startedAt
        resolve({
          blob: new Blob(this.chunks, { type: recorder.mimeType || 'audio/webm' }),
          ms,
          silent: ms < MIN_RECORDING_MS || this.peak < SILENCE_PEAK,
        })
      }
      recorder.stop()
    })
  }

  close() {
    clearInterval(this.meter)
    if (this.recorder?.state === 'recording') this.recorder.stop()
    this.stream?.getTracks().forEach((t) => t.stop())
    this.audioCtx?.close()
    this.stream = null
  }
}

export async function transcribe(sessionId: string, blob: Blob): Promise<string> {
  const res = await fetch(`/api/voice/transcribe?session_id=${encodeURIComponent(sessionId)}`, {
    method: 'POST',
    headers: { 'content-type': blob.type || 'audio/webm' },
    body: blob,
  })
  if (!res.ok) throw new Error((await res.json().catch(() => null))?.detail ?? `Transcription failed (${res.status})`)
  return (await res.json()).text
}

/** Gets the patient's voice ready on ElevenLabs while the doctor is still speaking. */
export function warmUp(sessionId: string) {
  fetch('/api/voice/warmup', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ session_id: sessionId }),
  }).catch(() => {})
}

/** Plays the patient's latest reply. Resolves when playback ends or is stopped. */
export function playReply(sessionId: string, audio: HTMLAudioElement): Promise<void> {
  audio.src = `/api/voice/speech?session_id=${encodeURIComponent(sessionId)}&t=${Date.now()}`
  return new Promise((resolve, reject) => {
    audio.onended = () => resolve()
    audio.onpause = () => resolve() // stopped by the doctor (interrupt)
    audio.onerror = () => reject(new Error('The patient could not speak (voice service error). The reply is shown as text.'))
    audio.play().catch(reject)
  })
}

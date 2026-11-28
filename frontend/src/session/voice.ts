// Push-to-talk and the patient's voice. With an API key the server hears and speaks (OpenAI);
// in mock mode the browser does both, so nothing is spent.
import type { AudioMeter } from './meter'

/** Plays the reply's audio pieces one after another. */
export class Player {
  private queue: { src: string; onStart?: () => void }[] = []
  private playing: HTMLAudioElement | null = null
  private waiters: (() => void)[] = []
  private utterance: SpeechSynthesisUtterance | null = null
  onSpeaking: (on: boolean) => void = () => {}
  meter: AudioMeter | null = null // set in orb view: measures how loud the patient is speaking

  enqueue(src: string, onStart?: () => void) {
    this.queue.push({ src, onStart })
    this.pump()
  }

  /** Mock mode: the browser reads the reply aloud. */
  say(text: string, gender: string) {
    if (!window.speechSynthesis) return
    this.stop()
    const u = new SpeechSynthesisUtterance(text)
    const voices = speechSynthesis.getVoices().filter((v) => v.lang.startsWith('en'))
    const female = /female|aria|jenny|zira|samantha|susan|hazel|libby|sonia/i
    const male = /\bmale|guy|david|mark|daniel|george|ryan|alex/i
    const wantFemale = gender.toLowerCase().startsWith('f')
    u.voice = voices.find((v) => (wantFemale ? female.test(v.name) : male.test(v.name) && !/female/i.test(v.name))) ?? voices[0] ?? null
    const done = () => {
      if (this.utterance !== u) return
      this.utterance = null
      this.onSpeaking(false)
      this.notify()
    }
    u.onend = done
    u.onerror = done
    this.utterance = u // keep a reference: Chrome may drop it before it finishes
    this.onSpeaking(true)
    speechSynthesis.speak(u)
  }

  /** Resolves once everything queued has been played (or playback was stopped). */
  whenIdle(): Promise<void> {
    return new Promise((resolve) => {
      if (!this.playing && !this.queue.length && !this.utterance) resolve()
      else this.waiters.push(resolve)
    })
  }

  stop() {
    this.queue = []
    if (this.playing) {
      const audio = this.playing
      this.playing = null
      audio.pause()
    }
    if (window.speechSynthesis) speechSynthesis.cancel()
    this.utterance = null
    this.onSpeaking(false)
    this.notify()
  }

  private pump() {
    if (this.playing) return
    const item = this.queue.shift()
    if (!item) {
      this.onSpeaking(false)
      this.notify()
      return
    }
    const audio = new Audio(item.src)
    this.meter?.attachElement(audio)
    this.playing = audio
    item.onStart?.()
    this.onSpeaking(true)
    const next = () => {
      if (this.playing === audio) {
        this.playing = null
        this.pump()
      }
    }
    audio.onended = next
    audio.onerror = next
    audio.play().catch(next)
  }

  private notify() {
    const waiters = this.waiters
    this.waiters = []
    waiters.forEach((w) => w())
  }
}

export type Heard = { text: string } | { audio_b64: string; audio_name: string }

type SpeechRecognitionLike = {
  lang: string
  continuous: boolean
  interimResults: boolean
  onresult: (e: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void
  onerror: (e: { error: string }) => void
  onend: () => void
  start: () => void
  stop: () => void
}

/** Records a spoken turn and sends it when stopped. */
export class Recorder {
  private stream: MediaStream | null = null
  private microphoneRequest: Promise<MediaStream> | null = null
  private recorder: MediaRecorder | null = null
  private recognition: SpeechRecognitionLike | null = null
  private listening = false
  meter: AudioMeter | null = null // set in orb view: measures the microphone

  private serverVoice: boolean
  private onHeard: (heard: Heard) => void
  private onError: (message: string) => void
  private onInterim: (text: string) => void

  constructor(
    serverVoice: boolean,
    onHeard: (heard: Heard) => void,
    onError: (message: string) => void,
    onInterim: (text: string) => void = () => {},
  ) {
    this.serverVoice = serverVoice
    this.onHeard = onHeard
    this.onError = onError
    this.onInterim = onInterim
  }

  async start() {
    if (this.listening) return
    this.listening = true // before any await: a quick stop during the permission prompt is seen
    try {
      if (this.serverVoice) {
        if (!this.stream) {
          const request = this.microphoneRequest ?? navigator.mediaDevices.getUserMedia({ audio: true })
          this.microphoneRequest = request
          try {
            const stream = await request
            if (this.microphoneRequest !== request) {
              if (this.stream !== stream) stream.getTracks().forEach((track) => track.stop())
              return
            }
            this.stream = stream
          } finally {
            if (this.microphoneRequest === request) this.microphoneRequest = null
          }
        }
        if (!this.listening || this.recorder) return
        this.meter?.attachStream(this.stream)
        const mime = ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4'].find((m) => MediaRecorder.isTypeSupported(m))
        const recorder = new MediaRecorder(this.stream, mime ? { mimeType: mime } : undefined)
        const chunks: Blob[] = []
        recorder.ondataavailable = (e) => e.data.size && chunks.push(e.data)
        recorder.onstop = async () => {
          const blob = new Blob(chunks, { type: recorder.mimeType })
          if (blob.size < 1500) return this.onError('That was too short. Press to talk and try again.')
          const b64 = await new Promise<string>((resolve) => {
            const reader = new FileReader()
            reader.onload = () => resolve(String(reader.result).split(',')[1])
            reader.readAsDataURL(blob)
          })
          this.onHeard({ audio_b64: b64, audio_name: `speech.${recorder.mimeType.includes('mp4') ? 'mp4' : 'webm'}` })
        }
        this.recorder = recorder
        recorder.start()
      } else {
        const w = window as unknown as Record<string, new () => SpeechRecognitionLike>
        const Recognition = w.SpeechRecognition || w.webkitSpeechRecognition
        if (!Recognition) throw new Error('This browser has no speech recognition. Use Chrome or Edge, or type instead.')
        const recognition = new Recognition()
        recognition.lang = 'en-US'
        recognition.continuous = true
        recognition.interimResults = true
        let heard = ''
        let failed = ''
        recognition.onresult = (e) => {
          heard = Array.from(e.results).map((r) => r[0].transcript).join(' ').trim()
          this.onInterim(heard)
        }
        recognition.onerror = (e) => {
          failed = e.error
        }
        recognition.onend = () => {
          if (this.recognition !== recognition) return
          this.recognition = null
          this.listening = false
          this.onInterim('')
          if (heard) this.onHeard({ text: heard })
          else
            this.onError(
              failed === 'not-allowed'
                ? 'Microphone access was blocked. Allow it in the browser and try again.'
                : "I didn't catch anything. Try again or type.",
            )
        }
        this.recognition = recognition
        recognition.start()
      }
    } catch (err) {
      this.listening = false
      const e = err as Error
      this.onError(e.name === 'NotAllowedError' ? 'Microphone access was blocked. Allow it in the browser and try again.' : e.message)
    }
  }

  stop() {
    if (!this.listening) return
    this.listening = false
    if (this.recorder) {
      const r = this.recorder
      this.recorder = null
      r.stop() // its onstop sends the recording
    } else if (this.recognition) {
      this.recognition.stop() // its onend sends what was heard
    }
  }

  /** Microphone off (after the consultation). */
  release() {
    if (this.recorder) this.recorder.onstop = null
    this.stop()
    this.recognition = null
    this.microphoneRequest = null
    this.stream?.getTracks().forEach((t) => t.stop())
    this.stream = null
  }
}

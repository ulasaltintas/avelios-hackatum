import { useEffect, useRef, useState, type FormEvent } from 'react'
import type { Preferences } from '../onboarding/options'
import { createSession, sendMessage, type SessionInfo } from './api'
import { playReply, Recorder, transcribe, warmUp } from './voice'

type Message = { role: 'doctor' | 'patient'; text: string }
type VoiceStatus = 'recording' | 'transcribing' | 'thinking' | 'speaking'

const STATUS_LABEL: Record<VoiceStatus, string> = {
  recording: 'Recording — press Send when you are done',
  transcribing: 'Listening…',
  thinking: 'Patient is thinking…',
  speaking: 'Patient is speaking… (press Talk to interrupt)',
}

export default function PatientSession({ prefs, onEditPreferences }: { prefs: Preferences; onEditPreferences: () => void }) {
  const [session, setSession] = useState<SessionInfo | null>(null)
  const [messages, setMessages] = useState<Message[]>([])
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [voiceStatus, setVoiceStatus] = useState<VoiceStatus | null>(null)
  const [spoken, setSpoken] = useState(false) // patient replies out loud (turned on by the first Talk)
  const recorder = useRef<Recorder | null>(null)
  const player = useRef<HTMLAudioElement | null>(null)
  const started = useRef(false) // StrictMode runs effects twice in dev; start one session only
  const bottom = useRef<HTMLDivElement>(null)

  function stopSpeaking() {
    player.current?.pause()
  }

  useEffect(() => () => recorder.current?.close(), []) // release the mic when leaving the page

  /** Sends the doctor's question, streams the patient's reply into the chat and, if voice is on, speaks it. */
  async function ask(text: string, sessionId: string, speak: boolean) {
    setBusy(true)
    setError(null)
    setMessages((m) => [...m, { role: 'doctor', text }, { role: 'patient', text: '' }])
    try {
      if (speak) setVoiceStatus('thinking')
      await sendMessage(sessionId, text, (piece) =>
        setMessages((m) => {
          const last = m[m.length - 1]
          return [...m.slice(0, -1), { ...last, text: last.text + piece }]
        }),
      )
      if (speak) {
        setVoiceStatus('speaking')
        player.current ??= new Audio()
        await playReply(sessionId, player.current)
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
      setMessages((m) => (m[m.length - 1]?.text === '' ? m.slice(0, -1) : m))
    } finally {
      setBusy(false)
      setVoiceStatus((s) => (s === 'recording' ? s : null)) // the doctor may already be talking again
    }
  }

  /** Mic button: first press starts recording, second press sends it. */
  async function onMic() {
    if (!session) return
    setError(null)
    if (voiceStatus === 'recording') {
      const rec = await recorder.current!.stop()
      if (rec.silent) {
        setVoiceStatus(null)
        setError('Nothing heard — check your microphone and try again.')
        return
      }
      setVoiceStatus('transcribing')
      try {
        const text = (await transcribe(session.session_id, rec.blob)).trim()
        if (!text) throw new Error("Couldn't make out what you said — please try again.")
        await ask(text, session.session_id, true)
      } catch (e) {
        setVoiceStatus(null)
        setError(e instanceof Error ? e.message : String(e))
      }
      return
    }
    stopSpeaking() // pressing Talk while the patient speaks interrupts them
    try {
      recorder.current ??= new Recorder()
      await recorder.current.start()
      if (!spoken) warmUp(session.session_id)
      setSpoken(true)
      setVoiceStatus('recording')
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
  }

  async function start() {
    stopSpeaking()
    if (voiceStatus === 'recording') await recorder.current?.stop()
    setVoiceStatus(null)
    setSpoken(false)
    setError(null)
    setSession(null)
    setMessages([])
    try {
      const s = await createSession(prefs)
      setSession(s) // the doctor speaks first, so the chat starts empty
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
  }

  useEffect(() => {
    if (started.current) return
    started.current = true
    start()
    // eslint-disable-next-line react-hooks/exhaustive-deps -- start once on mount
  }, [])

  useEffect(() => {
    bottom.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages])

  async function onSubmit(e: FormEvent) {
    e.preventDefault()
    const text = input.trim()
    if (!text || !session || busy || voiceStatus) return
    setInput('')
    stopSpeaking()
    await ask(text, session.session_id, spoken) // typed questions are answered out loud once voice is on
  }

  const p = session?.patient
  const carer = session && session.speaker.toLowerCase() !== 'patient'
  const age = p?.age ? (/^\d+$/.test(String(p.age)) ? `${p.age} years` : p.age) : null

  return (
    <div className="bg-aurora flex h-screen flex-col">
      <header className="border-b border-white/10">
        <div className="mx-auto flex max-w-3xl items-center justify-between gap-4 px-4 py-4 sm:px-8">
          <div className="min-w-0">
            <h1 className="truncate text-lg font-semibold">
              {p ? [p.name, age, p.gender].filter(Boolean).join(' · ') : 'Finding your patient…'}
            </h1>
            {session && (
              <p className="truncate text-sm text-white/50">
                {carer ? `You are talking to the ${session.speaker}` : 'You are talking to the patient'} ·{' '}
                {session.persona}
              </p>
            )}
          </div>
          <div className="flex shrink-0 gap-2">
            {spoken && (
              <button
                onClick={() => {
                  stopSpeaking()
                  setSpoken(false)
                }}
                title="Stop speaking replies out loud"
                className="rounded-full px-4 py-2 text-sm font-medium text-white/70 transition hover:bg-white/5 hover:text-white"
              >
                🔇 Mute patient
              </button>
            )}
            <button
              onClick={start}
              disabled={busy}
              className="rounded-full border border-mint/40 px-4 py-2 text-sm font-medium text-mint transition hover:bg-mint/10 disabled:opacity-40"
            >
              New patient
            </button>
            <button
              onClick={onEditPreferences}
              className="rounded-full px-4 py-2 text-sm font-medium text-white/70 transition hover:bg-white/5 hover:text-white"
            >
              Preferences
            </button>
          </div>
        </div>
      </header>

      <main className="flex-1 overflow-y-auto">
        <div className="mx-auto flex max-w-3xl flex-col gap-3 px-4 py-6 sm:px-8">
          {session?.note && <p className="text-center text-sm text-white/50">{session.note}</p>}
          {session && messages.length === 0 && (
            <p className="text-center text-sm text-white/50">
              The patient has just sat down. You start: greet them or ask what brings them in.
            </p>
          )}
          {messages.map((m, i) => (
            <div
              key={i}
              className={`max-w-[85%] rounded-2xl px-4 py-3 ${
                m.role === 'doctor'
                  ? 'self-end bg-mint text-navy-950'
                  : 'self-start border border-white/10 bg-navy-900/80 text-white'
              }`}
            >
              {m.text || <span className="text-white/40">…</span>}
            </div>
          ))}
          {voiceStatus && (
            <p className="self-center text-sm text-mint/80" aria-live="polite">
              {STATUS_LABEL[voiceStatus]}
            </p>
          )}
          {error && (
            <p className="self-center rounded-xl bg-rose/15 px-4 py-2 text-sm text-rose">
              {error}
              {/Failed to fetch|\((404|500|502|504)\)/.test(error) && ' — is the API running? (`npm run dev` starts it)'}
            </p>
          )}
          <div ref={bottom} />
        </div>
      </main>

      <form onSubmit={onSubmit} className="border-t border-white/10">
        <div className="mx-auto flex max-w-3xl gap-2 px-4 py-4 sm:px-8">
          <button
            type="button"
            onClick={onMic}
            disabled={!session || (busy && voiceStatus !== 'speaking') || voiceStatus === 'transcribing'}
            aria-pressed={voiceStatus === 'recording'}
            className={`shrink-0 rounded-full px-5 py-3 font-semibold transition disabled:opacity-40 ${
              voiceStatus === 'recording'
                ? 'animate-pulse bg-rose text-white'
                : 'border border-mint/50 text-mint hover:bg-mint/10'
            }`}
          >
            {voiceStatus === 'recording' ? '■ Send' : '🎤 Talk'}
          </button>
          <input
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder={
              !session
                ? 'Waiting for patient…'
                : spoken
                  ? 'Talk, or type a question…'
                  : messages.length === 0
                    ? 'Say hello to the patient…'
                    : 'Ask the patient a question…'
            }
            disabled={!session}
            autoFocus
            className="min-w-0 flex-1 rounded-full border border-white/15 bg-navy-900/80 px-5 py-3 text-white placeholder:text-white/40 focus:border-mint/60 focus:outline-none"
          />
          <button
            type="submit"
            disabled={!session || busy || !!voiceStatus || !input.trim()}
            className="rounded-full bg-mint px-6 py-3 font-semibold text-navy-950 transition hover:bg-mint-soft disabled:opacity-40"
          >
            Send
          </button>
        </div>
      </form>
    </div>
  )
}

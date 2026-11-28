import { useEffect, useRef, useState, type FormEvent } from 'react'
import type { Preferences } from '../onboarding/options'
import { createSession, sendMessage, type SessionInfo } from './api'

type Message = { role: 'doctor' | 'patient'; text: string }

export default function PatientSession({ prefs, onEditPreferences }: { prefs: Preferences; onEditPreferences: () => void }) {
  const [session, setSession] = useState<SessionInfo | null>(null)
  const [messages, setMessages] = useState<Message[]>([])
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [ended, setEnded] = useState(false)
  const started = useRef(false) // StrictMode runs effects twice in dev; start one session only
  const bottom = useRef<HTMLDivElement>(null)

  async function start() {
    setError(null)
    setSession(null)
    setMessages([])
    setEnded(false)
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
    if (!text || !session || busy || ended) return
    setInput('')
    setBusy(true)
    setError(null)
    setMessages((m) => [...m, { role: 'doctor', text }, { role: 'patient', text: '' }])
    try {
      const finished = await sendMessage(session.session_id, text, (piece) =>
        setMessages((m) => {
          const last = m[m.length - 1]
          return [...m.slice(0, -1), { ...last, text: last.text + piece }]
        }),
      )
      if (finished) setEnded(true)
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
      setMessages((m) => (m[m.length - 1]?.text === '' ? m.slice(0, -1) : m))
    } finally {
      setBusy(false)
    }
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
          {ended && (
            <div className="mt-4 self-center text-center">
              <p className="text-sm font-medium text-white/70">Consultation ended</p>
              <button
                onClick={start}
                className="mt-3 rounded-full bg-mint px-5 py-2 text-sm font-semibold text-navy-950 transition hover:bg-mint-soft"
              >
                Next patient
              </button>
            </div>
          )}
          {error && (
            <p className="self-center rounded-xl bg-rose/15 px-4 py-2 text-sm text-rose">
              {error} — is the API running? (`npm run dev` starts it)
            </p>
          )}
          <div ref={bottom} />
        </div>
      </main>

      <form onSubmit={onSubmit} className="border-t border-white/10">
        <div className="mx-auto flex max-w-3xl gap-2 px-4 py-4 sm:px-8">
          <input
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder={
              !session
                ? 'Waiting for patient…'
                : ended
                  ? 'Consultation ended'
                  : messages.length === 0
                    ? 'Say hello to the patient…'
                    : 'Ask the patient a question…'
            }
            disabled={!session || ended}
            autoFocus
            className="min-w-0 flex-1 rounded-full border border-white/15 bg-navy-900/80 px-5 py-3 text-white placeholder:text-white/40 focus:border-mint/60 focus:outline-none"
          />
          <button
            type="submit"
            disabled={!session || busy || ended || !input.trim()}
            className="rounded-full bg-mint px-6 py-3 font-semibold text-navy-950 transition hover:bg-mint-soft disabled:opacity-40"
          >
            Send
          </button>
        </div>
      </form>
    </div>
  )
}

import { useEffect, useRef, useState, type FormEvent } from 'react'
import Icon from '../Icon'
import Logo from '../Logo'
import type { Preferences } from '../onboarding/options'
import {
  createSession,
  endSession,
  getStatus,
  sendTurn,
  type ReportProgress as Progress,
  type Results,
  type SessionInfo,
  type Status,
  type Hint,
  getHint,
} from './api'
import { AudioMeter } from './meter'
import Orb, { type OrbState } from './Orb'
import Notes from './Notes'
import ReportProgress from './ReportProgress'
import ResultsView from './Results'
import { recordConsultation, recordUnfinished } from './history'
import { Player, Recorder, type Heard } from './voice'

type Message = { role: 'doctor' | 'patient'; text: string }

type View = 'chat' | 'orb'

// Per-browser conveniences (view, subtitles): remembered if storage works, harmless if it doesn't.
function remembered<T extends string>(key: string, allowed: readonly T[], fallback: T): T {
  try {
    const v = localStorage.getItem(key)
    return allowed.includes(v as T) ? (v as T) : fallback
  } catch {
    return fallback
  }
}
function remember(key: string, value: string) {
  try {
    localStorage.setItem(key, value)
  } catch {
    // private window or blocked storage: the choice just isn't remembered
  }
}

// The patient's mood at a glance in the header (the word is in the tooltip).
const MOOD_EMOJI: Record<string, string> = {
  neutral: '😐', anxious: '😰', worried: '😟', in_pain: '😣', tired: '😴', embarrassed: '😳',
  irritated: '😠', sad: '😢', relieved: '😌', amused: '😄',
}

/** "Try again" from the history page: that session's id and its report, to show the progress. */
export type StartFrom = { retryOf: string; previous: { results: Results; attempt: number; comparedTo?: number } | null }

export default function PatientSession({
  prefs,
  startFrom,
  onEditPreferences,
  onHome,
}: {
  prefs: Preferences
  startFrom?: StartFrom
  onEditPreferences: () => void
  onHome: () => void
}) {
  const [status, setStatus] = useState<Status | null>(null)
  const [session, setSession] = useState<SessionInfo | null>(null)
  const [messages, setMessages] = useState<Message[]>([])
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [ended, setEnded] = useState(false)
  const [emotion, setEmotion] = useState('neutral')
  const [voiceOn, setVoiceOn] = useState(true) // the patient speaks by default (voice costs a little per reply)
  const [listening, setListening] = useState(false)
  const [speaking, setSpeaking] = useState(false)
  const [results, setResults] = useState<Results | null>(null)
  // "Try again": the report of the previous attempt with the same patient, to show the progress
  const [previous, setPrevious] = useState<{ results: Results; attempt: number; comparedTo?: number } | null>(null)
  const [hint, setHint] = useState<Hint | null>(null) // the last hint, or the warning once all 3 are used
  const [hintBusy, setHintBusy] = useState(false)
  // Hints left this consultation. Kept apart from the hint box, so closing the box doesn't reset the count.
  const [hintsLeft, setHintsLeft] = useState(3)
  const [scoring, setScoring] = useState(false)
  const [reportProgress, setReportProgress] = useState<Progress | null>(null) // steps of the report being written
  const [view, setView] = useState<View>(() => remembered('vip.view', ['chat', 'orb'] as const, 'chat'))
  const [subtitles, setSubtitles] = useState(() => remembered('vip.subtitles', ['on', 'off'] as const, 'on') === 'on')
  // The student's own notepad: open or closed is remembered; the notes themselves last until the next patient.
  const [notesOpen, setNotesOpen] = useState(() => remembered('vip.notes', ['open', 'closed'] as const, 'closed') === 'open')
  const [notes, setNotes] = useState('')
  const meter = useRef(new AudioMeter())
  const [generating, setGenerating] = useState(false) // writing a brand-new patient (10-30 s)
  const started = useRef(false) // StrictMode runs effects twice in dev; start one session only
  const asked = useRef(0) // questions answered in this consultation (for the history)
  const bottom = useRef<HTMLDivElement>(null)
  const player = useRef(new Player())
  const recorder = useRef<Recorder | null>(null)
  // The reply being spoken: what the student has heard so far, so an interruption is remembered right.
  const current = useRef<{ heard: string[]; full: string; finished: boolean } | null>(null)
  const sendRef = useRef<(input: Heard) => void>(() => {})
  // Pressing talk while the patient speaks cuts them off after this delay (not when the student's turn is
  // sent), so the student isn't talking over them. What they had said by then goes with the next turn.
  const CUT_OFF_MS = 800
  const cutOffTimer = useRef<number | undefined>(undefined)
  const cutOffHeard = useRef<string | undefined>(undefined)

  /** Stop the patient mid-reply and remember what the student heard of it. */
  function cutOff() {
    window.clearTimeout(cutOffTimer.current)
    const prev = current.current
    if (!prev || prev.finished) return
    player.current.stop()
    prev.finished = true
    const heard = prev.heard.join(' ')
    cutOffHeard.current = heard
    setLast(heard ? `${heard} —` : '—')
  }

  async function start(generate = false, retry = false, from?: StartFrom) {
    const retryOf = from?.retryOf ?? (retry && session && results ? session.session_id : undefined)
    setPrevious(from ? from.previous : retryOf && results ? { results, attempt: (previous?.attempt ?? 0) + 1 } : null)
    setGenerating(generate)
    player.current.stop()
    window.clearTimeout(cutOffTimer.current)
    cutOffHeard.current = undefined
    current.current = null
    setError(null)
    setSession(null)
    setMessages([])
    setEnded(false)
    setResults(null)
    setHint(null)
    setHintsLeft(3) // a new patient: hints start again
    asked.current = 0
    setNotes('')
    setEmotion('neutral')
    try {
      const st = status ?? (await getStatus())
      setStatus(st)
      if (!recorder.current)
        recorder.current = new Recorder(
          st.voice !== 'browser', // the server hears and speaks (ElevenLabs or OpenAI)
          (heard) => {
            setListening(false)
            sendRef.current(heard)
          },
          (message) => {
            window.clearTimeout(cutOffTimer.current) // the mic failed: let the patient finish
            setListening(false)
            setError(message)
          },
          (interim) => setInput(interim),
        )
      const s = await createSession(prefs, generate, retryOf)
      setSession(s) // the doctor speaks first, so the chat starts empty
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setGenerating(false)
    }
  }

  useEffect(() => {
    player.current.onSpeaking = setSpeaking
    if (started.current) return
    started.current = true
    start(false, false, startFrom)
    // eslint-disable-next-line react-hooks/exhaustive-deps -- start once on mount
  }, [])

  useEffect(() => {
    bottom.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages, ended])

  // Orb view measures the microphone and the patient's voice so the orb can move with them.
  useEffect(() => {
    const m = view === 'orb' ? meter.current : null
    player.current.meter = m
    if (recorder.current) recorder.current.meter = m
  }, [view, session])

  const setLast = (text: string) =>
    setMessages((m) => {
      const last = m[m.length - 1]
      return last?.role === 'patient' ? [...m.slice(0, -1), { ...last, text }] : m
    })

  async function send(heard: Heard) {
    if (!session || ended) return
    // Talking over the patient cuts them off; the server is told what was actually heard.
    cutOff()
    const interrupted = cutOffHeard.current
    cutOffHeard.current = undefined
    const voiced = voiceOn && !!status && status.voice !== 'browser'
    const turn = { heard: [] as string[], full: '', finished: false }
    current.current = turn
    setBusy(true)
    setError(null)
    setMessages((m) => [...m, ...('text' in heard ? [{ role: 'doctor' as const, text: heard.text }] : []), { role: 'patient', text: '' }])
    try {
      const result = await sendTurn(
        session.session_id,
        { ...heard, ...(interrupted !== undefined ? { interrupted_heard: interrupted } : {}) },
        voiced,
        {
          onTranscript: (text) => {
            if ('text' in heard) return
            setMessages((m) => [...m.slice(0, -1), { role: 'doctor', text }, m[m.length - 1]])
          },
          onText: setLast,
          onAudio: (piece) =>
            player.current.enqueue(piece.src, () => {
              if (turn.finished) return
              turn.heard.push(piece.text)
              setLast(turn.heard.join(' '))
              setEmotion(piece.emotion)
            }),
        },
      )
      turn.full = result.reply
      asked.current += 1
      recordUnfinished(session, asked.current, 3 - hintsLeft) // kept even if feedback is never asked for
      setEmotion(result.emotion)
      if (!voiced) {
        setLast(result.reply)
        if (voiceOn && status?.voice === 'browser') player.current.say(result.reply, session.patient.gender)
      }
      setBusy(false)
      await player.current.whenIdle()
      if (current.current === turn && !turn.finished) {
        turn.finished = true
        setLast(result.reply)
      }
      if (result.ending && current.current === turn) {
        setEnded(true)
        recorder.current?.release() // microphone off
      }
    } catch (err) {
      // The server takes a failed turn back, so don't leave half a reply on screen.
      player.current.stop()
      turn.finished = true
      setError(err instanceof Error ? err.message : String(err))
      setMessages((m) => (m[m.length - 1]?.role === 'patient' ? m.slice(0, -1) : m))
    } finally {
      setBusy(false)
    }
  }
  useEffect(() => {
    sendRef.current = send // the recorder calls the latest send
  })

  function onSubmit(e: FormEvent) {
    e.preventDefault()
    if (view === 'orb') meter.current.unlock()
    const text = input.trim()
    if (!text || !session || busy || ended || listening) return
    setInput('')
    send({ text })
  }

  async function askHint() {
    if (!session || hintBusy) return
    setHintBusy(true)
    try {
      const next = await getHint(session.session_id)
      setHint(next)
      setHintsLeft(next.limit_reached ? 0 : next.left)
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setHintBusy(false)
    }
  }

  async function finish() {
    if (!session) return
    player.current.stop()
    recorder.current?.release()
    setListening(false)
    setScoring(true)
    setReportProgress(null)
    setError(null)
    try {
      const report = await endSession(session.session_id, setReportProgress)
      recordConsultation(report, session) // the student's history, with the date it was treated
      setResults(report)
      setEnded(true)
    } catch (err) {
      setError(`Couldn't write your feedback: ${err instanceof Error ? err.message : String(err)}`)
    } finally {
      setScoring(false)
      setReportProgress(null)
    }
  }

  function toggleTalk() {
    if (listening) {
      setListening(false)
      recorder.current?.stop()
      return
    }
    if (!session || ended || busy || !recorder.current) return
    if (view === 'orb') meter.current.unlock()
    setError(null)
    setListening(true)
    recorder.current.start()
    if (speaking) {
      window.clearTimeout(cutOffTimer.current)
      cutOffTimer.current = window.setTimeout(cutOff, CUT_OFF_MS)
    }
  }

  const talkRef = useRef(toggleTalk)
  useEffect(() => {
    talkRef.current = toggleTalk
  })
  useEffect(() => {
    if (view !== 'orb') return
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.code !== 'Space' || e.defaultPrevented) return
      if (e.target instanceof Element && e.target.closest('button, input, textarea, select, a[href], [contenteditable]')) return
      e.preventDefault()
      if (!e.repeat) talkRef.current()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [view])

  function switchView(next: View) {
    setView(next)
    remember('vip.view', next)
  }
  function toggleNotes(open = !notesOpen) {
    setNotesOpen(open)
    remember('vip.notes', open ? 'open' : 'closed')
  }
  function toggleSubtitles() {
    setSubtitles(!subtitles)
    remember('vip.subtitles', subtitles ? 'off' : 'on')
  }

  const orbState: OrbState = ended ? 'ended' : listening ? 'listening' : speaking ? 'speaking' : busy ? 'thinking' : 'idle'
  const orbLevel = () =>
    orbState === 'listening' ? meter.current.level('input') : orbState === 'speaking' ? meter.current.level('output') : 0
  const lastDoctor = [...messages].reverse().find((m) => m.role === 'doctor')?.text
  const lastPatient = [...messages].reverse().find((m) => m.role === 'patient')?.text
  const orbHint = !session
    ? generating ? 'Writing a new patient…' : 'Finding your patient…'
    : ended
      ? 'Consultation ended'
      : listening
        ? 'Listening… press again to send'
        : speaking
          ? 'Speaking… press to interrupt'
          : busy
            ? 'Thinking…'
            : messages.length === 0
              ? 'Press the orb (or Space) and say hello'
              : 'Press the orb (or Space) to talk'

  const p = session?.patient
  const carer = session && session.speaker.toLowerCase() !== 'patient'
  const age = p ? (p.age_text ?? `${p.age} years`) : null

  const endedAndError = (
    <>
            {ended && (
              <div className="mt-4 self-center text-center">
                <p className="text-sm font-medium text-white/70">Consultation ended</p>
                <div className="mt-3 flex justify-center gap-2">
                  <button
                    onClick={finish}
                    disabled={scoring}
                    className="rounded-full bg-mint px-5 py-2 text-sm font-semibold text-navy-950 transition hover:bg-mint-soft disabled:opacity-40"
                  >
                    {scoring ? 'Writing feedback…' : 'See your feedback'}
                  </button>
                  <button
                    onClick={() => start()}
                    disabled={scoring}
                    className="rounded-full border border-mint/40 px-5 py-2 text-sm font-medium text-mint transition hover:bg-mint/10 disabled:opacity-40"
                  >
                    Next patient
                  </button>
                </div>
              </div>
            )}
            {error && (
              <p className="self-center rounded-xl bg-rose/15 px-4 py-2 text-sm text-rose">
                {error} Is the server running? `npm run dev` starts it.
              </p>
            )}
    </>
  )

  if (results && session) {
    return (
      <ResultsView
        results={results}
        session={session}
        previous={previous}
        onNext={() => start()}
        onRetry={() => start(false, true)}
        onEditPreferences={onEditPreferences}
        onHome={onHome}
      />
    )
  }

  return (
    <div className="bg-aurora flex h-screen flex-col">
      {scoring && <ReportProgress progress={reportProgress} />}
      <header className="border-b border-white/10">
        {/* Wraps instead of cutting off: on narrow screens the buttons move below the patient's details. */}
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-x-6 gap-y-3 px-4 py-4 sm:px-8">
          <div className="flex shrink-0 items-center gap-3">
          <button onClick={onHome} title="Back to the start screen" aria-label="Anamnesis home" className="shrink-0">
            <Logo className="h-9 w-9" />
          </button>
          <div>
            <h1 className="text-lg font-semibold whitespace-nowrap [text-wrap:nowrap]">
              {p ? [p.name, age, p.gender].filter(Boolean).join(' · ') : generating ? 'Writing a new patient… (10-30 s)' : 'Finding your patient…'}
            </h1>
            {session && (
              <p className="text-sm whitespace-nowrap text-white/65">
                {carer ? `You are talking to the ${session.speaker}` : 'You are talking to the patient'} ·{' '}
                {session.persona.label} ·{' '}
                <span
                  title={(emotion || 'neutral').replace('_', ' ')}
                  aria-label={`Mood: ${(emotion || 'neutral').replace('_', ' ')}`}
                  className={speaking ? 'text-mint' : ''}
                >
                  {MOOD_EMOJI[emotion] ?? MOOD_EMOJI.neutral}
                </span>
              </p>
            )}
          </div>
          </div>
          <div className="flex shrink-0 flex-wrap items-center gap-2">
            <div role="group" aria-label="View" className="flex rounded-full border border-white/15 p-0.5">
              {(['chat', 'orb'] as const).map((v) => (
                <button
                  key={v}
                  onClick={() => switchView(v)}
                  aria-pressed={view === v}
                  className={`rounded-full px-3 py-1.5 text-sm font-medium capitalize transition ${
                    view === v ? 'bg-white/15 text-white' : 'text-white/60 hover:text-white'
                  }`}
                >
                  {v}
                </button>
              ))}
            </div>
            {status && (
              <button
                onClick={() => {
                  if (voiceOn) player.current.stop()
                  setVoiceOn(!voiceOn)
                }}
                aria-pressed={voiceOn}
                title={voiceOn ? 'The patient speaks their answers' : 'The patient answers in text only'}
                className={`rounded-full px-4 py-2 text-sm font-medium transition ${
                  voiceOn ? 'bg-mint/15 text-mint' : 'text-white/70 hover:bg-white/5 hover:text-white'
                }`}
              >
                {voiceOn ? 'Voice on' : 'Voice off'}
              </button>
            )}
            <button
              onClick={() => start()}
              disabled={busy || scoring || generating}
              className="rounded-full border border-mint/40 px-4 py-2 text-sm font-medium text-mint transition hover:bg-mint/10 disabled:opacity-40"
            >
              New patient
            </button>
            <button
              onClick={() => start(true)}
              disabled={busy || scoring || generating}
              title="A brand-new patient written for you in your chosen areas (10-30 s; a small OpenAI cost)"
              className="rounded-full border border-white/15 px-4 py-2 text-sm font-medium text-white/80 transition hover:border-mint/40 hover:text-mint disabled:opacity-40"
            >
              {generating ? 'Writing…' : 'Generate patient'}
            </button>
            <button
              onClick={() => toggleNotes()}
              aria-pressed={notesOpen}
              title={notesOpen ? 'Close your notes' : 'Open a notepad for this consultation'}
              className={`inline-flex items-center gap-1.5 rounded-full px-3 py-2 text-sm font-medium transition ${
                notesOpen ? 'bg-white/15 text-white' : 'text-white/70 hover:bg-white/5 hover:text-white'
              }`}
            >
              <Icon name="note" className="h-5 w-5" />
              Notes
            </button>
            <button
              onClick={onEditPreferences}
              title="Preferences"
              aria-label="Preferences"
              className="grid h-9 w-9 place-items-center rounded-full text-white/70 transition hover:bg-white/5 hover:text-white"
            >
              <Icon name="sliders" className="h-5 w-5" />
            </button>
            <button
              onClick={onHome}
              title="Back to the start screen"
              aria-label="Home"
              className="grid h-9 w-9 place-items-center rounded-full text-white/70 transition hover:bg-white/5 hover:text-white"
            >
              <Icon name="home" className="h-5 w-5" />
            </button>
          </div>
        </div>
      </header>

      <div className="flex min-h-0 flex-1">
      <div className="flex min-w-0 flex-1 flex-col">
      {view === 'chat' ? (
      <main className="flex-1 overflow-y-auto">
        <div className="mx-auto flex max-w-3xl flex-col gap-3 px-4 py-6 sm:px-8">
          {status?.mode === 'mock' && (
            <p className="text-center text-sm text-white/65">
              Mock mode (no API key): the patient gives simple offline answers and nothing is spent.
            </p>
          )}
          {session?.note && <p className="text-center text-sm text-white/65">{session.note}</p>}
          {session && messages.length === 0 && (
            <p className="text-center text-sm text-white/65">
              The patient has just sat down. You start: greet them or ask what brings them in. Type, or hold the mic
              to speak.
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
              {m.text || <span className="text-white/60">…</span>}
            </div>
          ))}
          {endedAndError}
          <div ref={bottom} />
        </div>
      </main>
      ) : (
      <main className="flex flex-1 flex-col items-center justify-center gap-6 overflow-y-auto px-4 py-6">
        {status?.mode === 'mock' && <p className="text-center text-sm text-white/65">Mock mode (no API key)</p>}
        {session?.note && <p className="text-center text-sm text-white/65">{session.note}</p>}
        <Orb
          state={orbState}
          emotion={emotion}
          level={orbLevel}
          onClick={toggleTalk}
          disabled={!session || ended || (busy && !speaking && !listening)}
        />
        <p className="text-sm font-medium text-white/60" aria-live="polite">
          {orbHint}
        </p>
        {!voiceOn && <p className="text-xs text-white/60">Voice is off: the patient only answers in text.</p>}
        {subtitles && (
          <div className="flex min-h-24 w-full max-w-xl flex-col items-center gap-2 text-center">
            {lastDoctor && <p className="text-sm text-white/60">You: {lastDoctor}</p>}
            {lastPatient && <p className="text-lg leading-snug text-white">{lastPatient}</p>}
          </div>
        )}
        <button
          type="button"
          onClick={toggleSubtitles}
          aria-pressed={subtitles}
          className={`rounded-full border px-3 py-1 text-xs font-medium transition ${
            subtitles ? 'border-mint/40 text-mint' : 'border-white/15 text-white/65 hover:text-white'
          }`}
        >
          CC · Subtitles {subtitles ? 'on' : 'off'}
        </button>
        <div className="flex w-full max-w-3xl flex-col">{endedAndError}</div>
      </main>
      )}

      {/* Orb view is voice only: the orb (or Space) replaces the mic button and the text box. */}
      <form onSubmit={onSubmit} className={view === 'chat' ? 'border-t border-white/10' : ''}>
        {view === 'chat' && (
          <div className="mx-auto flex max-w-3xl gap-2 px-4 py-4 sm:px-8">
            <button
              type="button"
              onClick={toggleTalk}
              disabled={!session || ended || (busy && !listening)}
              aria-label={listening ? 'Stop recording' : 'Press to talk'}
              title={listening ? 'Stop recording' : 'Press to talk'}
              className={`grid h-12 w-12 shrink-0 place-items-center rounded-full border transition disabled:opacity-40 ${
                listening
                  ? 'border-mint bg-mint text-navy-950 shadow-[0_0_0_6px_rgb(29_233_182/0.2)]'
                  : 'border-white/15 bg-navy-900/80 text-white/80 hover:border-mint/60'
              }`}
            >
              <svg viewBox="0 0 24 24" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth="2">
                <rect x="9" y="3" width="6" height="11" rx="3" />
                <path d="M5 11a7 7 0 0 0 14 0M12 18v3" strokeLinecap="round" />
              </svg>
            </button>
            <input
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder={
                !session
                  ? 'Waiting for patient…'
                  : ended
                    ? 'Consultation ended'
                    : listening
                      ? 'Listening… press again to send'
                      : messages.length === 0
                        ? 'Say hello to the patient…'
                        : 'Ask the patient a question…'
              }
              disabled={!session || ended}
              autoFocus
              className="min-w-0 flex-1 rounded-full border border-white/15 bg-navy-900/80 px-5 py-3 text-white placeholder:text-white/60 focus:border-mint/60 focus:outline-none"
            />
            <button
              type="submit"
              disabled={!session || busy || ended || !input.trim()}
              className="rounded-full bg-mint px-6 py-3 font-semibold text-navy-950 transition hover:bg-mint-soft disabled:opacity-40"
            >
              Send
            </button>
          </div>
        )}
        {session && !ended && (
          <div
            className={
              view === 'chat'
                ? 'mx-auto -mt-2 max-w-3xl px-4 pb-3 sm:px-8'
                : 'mx-auto max-w-3xl px-4 pt-2 pb-6 text-center sm:px-8'
            }
          >
            {hint && (
              <div
                role="status"
                className={`mb-3 rounded-2xl border px-4 py-3 text-left text-sm ${
                  hint.limit_reached
                    ? 'border-rose/40 bg-rose/10 text-white/90'
                    : 'border-amber-300/30 bg-amber-300/10 text-amber-50'
                }`}
              >
                <div className="flex items-start justify-between gap-3">
                  <div className="space-y-1.5">
                    {hint.limit_reached ? (
                      <p className="font-semibold text-rose">{hint.message}</p>
                    ) : (
                      <p>
                        <span className="font-semibold">Hint {hint.used} of 3: </span>
                        {hint.hint}
                      </p>
                    )}
                  </div>
                  <button
                    type="button"
                    onClick={() => setHint(null)}
                    aria-label="Close hint"
                    className="shrink-0 text-white/65 hover:text-white"
                  >
                    ×
                  </button>
                </div>
              </div>
            )}
            <div className={`flex items-center gap-4 ${view === 'chat' ? 'justify-end' : 'justify-center'}`}>
              <button
                type="button"
                onClick={askHint}
                disabled={hintBusy || scoring}
                title="Stuck? A nudge about what to ask next (3 per consultation)"
                aria-label={hintsLeft === 0 ? 'No hints left' : `Hint, ${hintsLeft} of 3 left`}
                className={`inline-flex items-center gap-2 rounded-full border px-3.5 py-1.5 text-sm font-medium transition disabled:opacity-40 ${
                  hintsLeft === 0
                    ? 'border-white/10 text-white/60 hover:text-white/70'
                    : 'border-amber-300/30 bg-amber-300/10 text-amber-100 hover:border-amber-300/60 hover:bg-amber-300/20'
                }`}
              >
                <Icon name="bulb" className={`h-4 w-4 ${hintsLeft === 0 ? 'opacity-50' : 'text-amber-300'}`} />
                {hintsLeft === 0 ? 'No hints left' : 'Hint'}
                {hintsLeft > 0 && (
                  <span aria-hidden className="flex gap-1">
                    {[0, 1, 2].map((i) => (
                      <span key={i} className={`h-1.5 w-1.5 rounded-full ${i < hintsLeft ? 'bg-amber-300' : 'bg-white/15'}`} />
                    ))}
                  </span>
                )}
              </button>
              {messages.length > 1 && (
                <button
                  type="button"
                  onClick={finish}
                  disabled={busy || scoring}
                  className="text-sm font-medium text-white/65 transition hover:text-mint disabled:opacity-40"
                >
                  {scoring ? 'Writing feedback…' : 'End consultation and get feedback'}
                </button>
              )}
            </div>
          </div>
        )}
      </form>
      </div>
      {notesOpen && <Notes text={notes} onChange={setNotes} onClose={() => toggleNotes(false)} />}
      </div>
    </div>
  )
}

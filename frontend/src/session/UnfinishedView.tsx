import { useState } from 'react'
import ReportProgress from './ReportProgress'
import { endSession, type ReportProgress as Progress, type Results, type SessionInfo } from './api'
import { formatDate } from './history'

// A consultation from the history that ended without feedback (the student left or started another patient).
// Shows what was said; feedback can still be written while the server remembers the session (3 hours).

export default function UnfinishedView({
  session,
  conversation,
  treatedAt,
  onFeedback,
  onRetry,
  onHome,
}: {
  session: SessionInfo
  conversation: NonNullable<Results['conversation']>
  treatedAt: string
  onFeedback: (results: Results) => void
  onRetry: () => void
  onHome: () => void
}) {
  const [scoring, setScoring] = useState(false)
  const [progress, setProgress] = useState<Progress | null>(null)
  const [error, setError] = useState<string | null>(null)
  const p = session.patient
  const questions = conversation.filter((t) => t.role === 'doctor').length

  async function feedback() {
    setScoring(true)
    setError(null)
    try {
      onFeedback(await endSession(session.session_id, setProgress))
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e)
      setError(
        /expired|unknown/i.test(msg)
          ? 'This consultation has expired, so feedback can no longer be written. Treat the patient again instead.'
          : `Couldn't write your feedback: ${msg}`,
      )
    } finally {
      setScoring(false)
      setProgress(null)
    }
  }

  return (
    <div className="bg-aurora min-h-screen">
      {scoring && <ReportProgress progress={progress} />}
      <div className="mx-auto max-w-4xl px-4 py-6 sm:px-8 sm:py-10">
        <header className="flex flex-wrap items-end justify-between gap-3 border-b border-white/10 pb-5">
          <div>
            <h1 className="text-2xl font-bold sm:text-3xl">
              {p.name}, {p.age_text ?? `${p.age} years`}
            </h1>
            <p className="mt-1 text-sm text-white/55">
              <time dateTime={treatedAt}>{formatDate(treatedAt)}</time> · {questions}{' '}
              {questions === 1 ? 'question' : 'questions'} · {session.persona.label} patient ·{' '}
              <span className="text-amber-300/90">no feedback yet</span>
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            <button
              onClick={() => void feedback()}
              disabled={scoring}
              className="rounded-full bg-mint px-6 py-2.5 text-sm font-semibold text-navy-950 transition hover:bg-mint-soft disabled:opacity-50"
            >
              {scoring ? 'Writing feedback…' : 'Get feedback now'}
            </button>
            <button
              onClick={onRetry}
              className="rounded-full border border-mint/50 px-5 py-2 text-sm font-semibold text-mint transition hover:bg-mint/10"
            >
              Treat {p.name.split(' ')[0]} again
            </button>
            <button
              onClick={onHome}
              className="rounded-full px-4 py-2 text-sm font-medium text-white/70 transition hover:bg-white/5 hover:text-white"
            >
              Home
            </button>
          </div>
        </header>

        {error && <p className="mt-5 rounded-xl bg-rose/15 px-4 py-2 text-sm text-rose">{error}</p>}

        <section className="mt-6 rounded-2xl border border-white/10 bg-navy-800/50 p-5">
          <h2 className="text-lg font-semibold">What was said</h2>
          {conversation.length === 0 ? (
            <p className="mt-2 text-sm text-white/60">Nothing was said yet.</p>
          ) : (
            <ol className="mt-4 space-y-3">
              {conversation.map((t, i) => (
                <li key={i} className={`flex ${t.role === 'doctor' ? 'justify-end' : 'justify-start'}`}>
                  <p
                    className={`max-w-[80%] rounded-2xl px-4 py-2 text-sm ${
                      t.role === 'doctor' ? 'bg-mint text-navy-950' : 'border border-white/10 bg-navy-900/60'
                    }`}
                  >
                    {t.text}
                  </p>
                </li>
              ))}
            </ol>
          )}
        </section>
      </div>
    </div>
  )
}

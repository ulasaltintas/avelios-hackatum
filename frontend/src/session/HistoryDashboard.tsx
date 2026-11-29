import { useState } from 'react'
import { byPatient, clearHistory, formatDate, isFinished, keyShare, type HistoryEntry, type Verdict } from './history'

// The start screen's dashboard: every patient this student has treated (in this browser), with the date of
// each consultation, the key-point score each time and the trend of the last consultations.

const VERDICT: Record<Verdict, { label: string; tone: string }> = {
  correct: { label: 'Diagnosis correct', tone: 'text-mint' },
  partly: { label: 'Diagnosis partly right', tone: 'text-mint-soft' },
  incorrect: { label: 'Diagnosis incorrect', tone: 'text-rose' },
  not_stated: { label: 'No diagnosis given', tone: 'text-white/60' },
}

export default function HistoryDashboard({
  entries,
  onOpen,
  onRetry,
  onCleared,
}: {
  entries: HistoryEntry[]
  onOpen: (entry: HistoryEntry) => void
  onRetry: (entry: HistoryEntry) => void
  onCleared: () => void
}) {
  const [confirming, setConfirming] = useState(false)
  if (!entries.length) return null
  const patients = byPatient(entries)
  const scored = [...entries].sort((a, b) => a.treatedAt.localeCompare(b.treatedAt)).filter((e) => keyShare(e) !== null)
  const recent = scored.slice(-12)
  const avg = recent.length ? recent.reduce((s, e) => s + (keyShare(e) ?? 0), 0) / recent.length : null
  const last = patients[0].latest.treatedAt
  const unfinished = entries.filter((e) => !isFinished(e)).length

  return (
    <section aria-labelledby="history-title" className="mt-16 border-t border-white/10 pt-8">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 id="history-title" className="text-2xl font-bold tracking-tight">Your patients</h2>
          <p className="mt-1 text-sm text-white/60">Saved in this browser only. Last practised {formatDate(last)}.</p>
        </div>
        {confirming ? (
          <span className="flex items-center gap-3 text-sm">
            <span className="text-white/70">Delete your whole history?</span>
            <button
              onClick={() => {
                clearHistory()
                setConfirming(false)
                onCleared()
              }}
              className="font-semibold text-rose hover:underline"
            >
              Delete
            </button>
            <button onClick={() => setConfirming(false)} className="text-white/70 hover:text-white">
              Cancel
            </button>
          </span>
        ) : (
          <button onClick={() => setConfirming(true)} className="text-sm text-white/55 hover:text-white">
            Clear history
          </button>
        )}
      </div>

      <div className="mt-5 grid gap-3 sm:grid-cols-4">
        <Stat label="Patients treated" value={`${patients.length}`} />
        <Stat
          label="Consultations"
          value={`${entries.length}`}
          hint={unfinished ? `${unfinished} without feedback` : undefined}
        />
        <Stat
          label="Key points found"
          value={avg === null ? '–' : `${Math.round(avg * 100)}%`}
          hint={recent.length ? `average of the last ${recent.length}` : 'no scored consultation yet'}
        />
        <Trend entries={recent} />
      </div>

      <ul className="mt-5 space-y-3">
        {patients.map(({ key, latest, attempts }) => (
          <li key={key} className="rounded-2xl border border-white/10 bg-navy-800/50 p-4 sm:p-5">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="min-w-0">
                <h3 className="font-semibold">
                  {latest.patient.name}
                  <span className="font-normal text-white/60">, {latest.patient.ageText ?? `${latest.patient.age} years`}</span>
                </h3>
                <p className="mt-0.5 text-sm text-white/60">
                  {latest.specialty} · {latest.persona} patient · treated {attempts.length}{' '}
                  {attempts.length === 1 ? 'time' : 'times'}
                </p>
              </div>
              <div className="flex shrink-0 gap-2">
                <button
                  onClick={() => onOpen(latest)}
                  className="rounded-full border border-white/20 px-4 py-1.5 text-sm font-medium text-white/80 transition hover:bg-white/5 hover:text-white"
                >
                  {isFinished(latest) ? 'Last report' : 'Last talk'}
                </button>
                <button
                  onClick={() => onRetry(latest)}
                  className="rounded-full border border-mint/50 px-4 py-1.5 text-sm font-semibold text-mint transition hover:bg-mint/10"
                >
                  Treat again
                </button>
              </div>
            </div>

            <ol className="mt-3 flex flex-wrap gap-2" aria-label={`Consultations with ${latest.patient.name}`}>
              {attempts.map((e, i) => (
                <li key={e.sessionId}>
                  <button
                    onClick={() => onOpen(e)}
                    title={e.verdict ? VERDICT[e.verdict].label : undefined}
                    className="flex flex-col items-start rounded-xl bg-navy-900/60 px-3 py-2 text-left text-xs transition hover:bg-navy-900"
                  >
                    <span className="text-white/55">
                      #{i + 1} · <time dateTime={e.treatedAt}>{formatDate(e.treatedAt)}</time>
                    </span>
                    <span className="mt-0.5 text-sm text-white/90">
                      {!isFinished(e) ? (
                        <span className="text-amber-300/90">
                          No feedback · {e.turns} {e.turns === 1 ? 'question' : 'questions'}
                        </span>
                      ) : e.tooShort ? (
                        <span className="text-white/60">Too short to score</span>
                      ) : (
                        <>
                          {e.keyTotal ? `${fmt(e.keyFound ?? 0)}/${e.keyTotal} key points` : `${e.turns} questions`}
                          {e.verdict && <span className={`ml-2 ${VERDICT[e.verdict].tone}`}>{shortVerdict(e.verdict)}</span>}
                        </>
                      )}
                    </span>
                  </button>
                </li>
              ))}
            </ol>
          </li>
        ))}
      </ul>
    </section>
  )
}

function Stat({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="rounded-2xl border border-white/10 bg-navy-800/50 px-4 py-3">
      <p className="text-xs text-white/60">{label}</p>
      <p className="mt-1 text-2xl font-bold">{value}</p>
      {hint && <p className="text-xs text-white/50">{hint}</p>}
    </div>
  )
}

/** The key-point share of the last consultations, oldest left. */
function Trend({ entries }: { entries: HistoryEntry[] }) {
  return (
    <div className="rounded-2xl border border-white/10 bg-navy-800/50 px-4 py-3">
      <p className="text-xs text-white/60">Trend</p>
      {entries.length < 2 ? (
        <p className="mt-2 text-sm text-white/50">Treat two patients to see a trend</p>
      ) : (
        <div className="mt-2 flex h-12 items-end gap-1" role="img" aria-label="Key points found in your last consultations">
          {entries.map((e) => {
            const share = keyShare(e) ?? 0
            return (
              <span
                key={e.sessionId}
                title={`${formatDate(e.treatedAt, false)}: ${Math.round(share * 100)}%`}
                className="flex-1 rounded-t bg-gradient-to-t from-azure to-mint"
                style={{ height: `${Math.max(share, 0.06) * 100}%` }}
              />
            )
          })}
        </div>
      )}
    </div>
  )
}

function shortVerdict(v: Verdict): string {
  return { correct: 'Dx right', partly: 'Dx partly', incorrect: 'Dx wrong', not_stated: 'no Dx' }[v]
}

function fmt(n: number): string {
  return Number.isInteger(n) ? `${n}` : n.toFixed(1)
}

import { useState, type ReactNode } from 'react'
import type { CheckItem, Communication, Fact, Rating, Results, SessionInfo } from './api'

// The results screen. Top: the numbers that matter and the hidden diagnosis. Then what went well and what
// to improve, the communication scores and the history coverage. Details sit in dropdowns, so the
// screen stays short.

export default function ResultsView({
  results: r,
  session,
  onNext,
  onEditPreferences,
}: {
  results: Results
  session: SessionInfo
  onNext: () => void
  onEditPreferences: () => void
}) {
  const c = r.coverage
  const f = r.feedback
  const comm = r.communication
  const p = session.patient

  return (
    <div className="bg-aurora min-h-screen">
      <div className="mx-auto max-w-4xl px-4 py-6 sm:px-8 sm:py-10">
        <header className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="text-2xl font-bold tracking-tight sm:text-3xl">How did it go?</h1>
            <p className="mt-1 text-white/60">
              {p.name}, {p.age_text ?? `${p.age} years`} · {r.turns} questions · {session.persona.label}
            </p>
          </div>
          <div className="flex gap-2">
            <button
              onClick={onNext}
              className="rounded-full bg-mint px-6 py-2.5 text-sm font-semibold text-navy-950 shadow-[0_10px_40px_-10px_rgb(29_233_182/0.7)] transition hover:bg-mint-soft"
            >
              Next patient
            </button>
            <button
              onClick={onEditPreferences}
              className="rounded-full px-4 py-2 text-sm font-medium text-white/70 transition hover:bg-white/5 hover:text-white"
            >
              Preferences
            </button>
          </div>
        </header>

        <main className="animate-rise mt-8 space-y-5">
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <Stat
              label="Key facts found"
              value={c.key_percent === null ? '–' : `${Math.round(c.key_percent)}%`}
              hint={c.key_percent === null ? 'No key facts marked for this case' : undefined}
            />
            <Stat label="All facts found" value={c.percent === null ? '–' : `${Math.round(c.percent)}%`} />
            {comm && (
              <Stat
                label="Emotional cues"
                value={comm.cues.raised ? `${comm.cues.handled}/${comm.cues.raised}` : '–'}
                hint={comm.cues.raised ? 'picked up' : 'The patient showed none'}
              />
            )}
            <DiagnosisCard diagnosis={r.diagnosis} likely={f?.likely_diagnoses_from_history ?? []} />
          </div>

          {r.feedback_note && <p className="rounded-xl bg-white/5 px-4 py-2 text-sm text-white/60">{r.feedback_note}</p>}

          {f && (
            <>
              <p className="rounded-2xl border border-white/10 bg-navy-800/50 p-5 text-white/85">{f.overall}</p>
              <div className="grid gap-3 sm:grid-cols-2">
                <Points title="What went well" items={f.strengths} good />
                <Points title="What to improve" items={f.improvements} good={false} />
              </div>
            </>
          )}

          {comm && <CommunicationCard comm={comm} />}

          <section className="rounded-2xl border border-white/10 bg-navy-800/50 p-2 backdrop-blur sm:p-3">
            <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 px-3 pt-2 pb-1">
              <h2 className="text-lg font-semibold">History coverage</h2>
              <Legend />
            </div>
            {r.coverage_method !== 'evidence' && (
              <p className="px-3 text-xs text-white/40">Approximate: the patient's own tracking (mock mode or check failed).</p>
            )}
            <div className="mt-1 divide-y divide-white/5">
              {c.categories.map((cat) => {
                const partial = cat.partial ?? []
                const total = cat.found.length + partial.length + cat.missed.length
                const share = total ? (cat.found.length + partial.length / 2) / total : 0
                const keyMissed = cat.missed.filter((x) => x.key).length
                return (
                  <Drop
                    key={cat.category}
                    summary={
                      <>
                        <span className="w-28 shrink-0 font-medium first-letter:uppercase sm:w-48">{cat.category}</span>
                        <Bar fraction={share} />
                        <span className="flex w-24 shrink-0 items-center justify-end gap-2 text-xs tabular-nums sm:w-36 sm:gap-2.5">
                          {keyMissed > 0 && (
                            <span className="rounded bg-rose/20 px-1.5 py-px font-semibold text-rose" title="Key facts missed">
                              {keyMissed} key
                            </span>
                          )}
                          <Count kind="found" n={cat.found.length} />
                          <Count kind="partly" n={partial.length} />
                          <Count kind="missed" n={cat.missed.length} />
                        </span>
                      </>
                    }
                  >
                    <ul className="space-y-2.5 text-sm">
                      {cat.found.map((x) => (
                        <FactItem key={x.clinical} fact={x} kind="found" />
                      ))}
                      {partial.map((x) => (
                        <FactItem key={x.clinical} fact={x} kind="partly" />
                      ))}
                      {cat.missed.map((x) => (
                        <FactItem key={x.clinical} fact={x} kind={x.key ? 'missedKey' : 'missed'} />
                      ))}
                    </ul>
                  </Drop>
                )
              })}
            </div>
          </section>

          <p className="px-1 text-xs leading-relaxed text-white/45">
            Practice feedback written by an AI, not a formal assessment of clinical skills. The patient was simulated
            and may contain errors.
          </p>
        </main>
      </div>
    </div>
  )
}

// ---------------------------------------------------------------- pieces

type MarkKind = 'found' | 'partly' | 'missed' | 'missedKey' | 'na'
const MARKS: Record<MarkKind, { sign: string; className: string; title: string }> = {
  found: { sign: '✓', className: 'bg-mint text-navy-950', title: 'Found' },
  partly: { sign: '½', className: 'bg-amber-300 text-navy-950', title: 'Partly' },
  missed: { sign: '✗', className: 'bg-white/15 text-white/70', title: 'Missed' },
  missedKey: { sign: '✗', className: 'bg-rose text-navy-950', title: 'Missed (key fact)' },
  na: { sign: '–', className: 'border border-white/20 text-white/40', title: "Didn't come up" },
}
const RATING_MARK: Record<Rating, MarkKind> = { done: 'found', partly: 'partly', not_done: 'missedKey', n_a: 'na' }

function Mark({ kind }: { kind: MarkKind }) {
  const m = MARKS[kind]
  return (
    <span
      title={m.title}
      aria-label={m.title}
      className={`mt-0.5 grid h-5 w-5 shrink-0 place-items-center rounded-full text-xs font-bold ${m.className}`}
    >
      {m.sign}
    </span>
  )
}

function Legend() {
  return (
    <span className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-white/50">
      {(['found', 'partly', 'missed'] as const).map((k) => (
        <span key={k} className="flex items-center gap-1.5">
          <Mark kind={k} /> {MARKS[k].title}
        </span>
      ))}
      <span className="flex items-center gap-1.5">
        <KeyBadge /> important for the diagnosis
      </span>
    </span>
  )
}

function KeyBadge() {
  return <span className="rounded bg-rose/20 px-1.5 py-px text-[10px] font-bold tracking-wide text-rose">KEY</span>
}

function Count({ kind, n }: { kind: 'found' | 'partly' | 'missed'; n: number }) {
  const color = { found: 'text-mint', partly: 'text-amber-300', missed: 'text-white/40' }[kind]
  if (!n) return null
  return (
    <span className={`flex items-center gap-1 ${color}`} title={MARKS[kind].title}>
      {MARKS[kind].sign}
      {n}
    </span>
  )
}

function Chevron() {
  return (
    <svg viewBox="0 0 20 20" fill="currentColor" aria-hidden className="h-4 w-4 shrink-0 text-white/40 transition group-open:rotate-90">
      <path d="M7.2 4.2a1 1 0 0 1 1.4 0l5.1 5.1a1 1 0 0 1 0 1.4l-5.1 5.1a1 1 0 1 1-1.4-1.4L11.6 10 7.2 5.6a1 1 0 0 1 0-1.4Z" />
    </svg>
  )
}

/** A row that opens on click. */
function Drop({ summary, children }: { summary: ReactNode; children: ReactNode }) {
  return (
    <details className="group">
      <summary className="flex cursor-pointer list-none items-center gap-3 rounded-xl px-3 py-3 outline-none transition hover:bg-white/5 focus-visible:ring-2 focus-visible:ring-mint/60 [&::-webkit-details-marker]:hidden">
        <Chevron />
        {summary}
      </summary>
      <div className="pr-3 pb-4 pl-10">{children}</div>
    </details>
  )
}

function Bar({ fraction, tone = 'from-mint to-azure' }: { fraction: number; tone?: string }) {
  return (
    <span className="h-1.5 min-w-10 flex-1 overflow-hidden rounded-full bg-white/10">
      <span
        className={`block h-full rounded-full bg-gradient-to-r ${tone}`}
        style={{ width: `${Math.round(Math.max(0, Math.min(1, fraction)) * 100)}%` }}
      />
    </span>
  )
}

function Stat({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="rounded-2xl border border-white/10 bg-navy-800/40 p-5 backdrop-blur">
      <p className="text-sm text-white/50">{label}</p>
      <p className="text-gradient mt-1 text-4xl font-bold">{value}</p>
      {hint && <p className="mt-1 text-xs text-white/40">{hint}</p>}
    </div>
  )
}

function DiagnosisCard({ diagnosis, likely }: { diagnosis: string | null; likely: string[] }) {
  const [shown, setShown] = useState(false)
  return (
    <div className="rounded-2xl border border-white/10 bg-navy-800/40 p-5 backdrop-blur">
      <p className="text-sm text-white/50">Diagnosis</p>
      {shown ? (
        <>
          <p className="mt-1 font-semibold text-mint">{diagnosis || 'Not given for this case.'}</p>
          {likely.length > 0 && <p className="mt-2 text-xs text-white/50">Your history points to: {likely.join(', ')}</p>}
          <button onClick={() => setShown(false)} className="mt-2 text-xs text-white/40 transition hover:text-white/70">
            Hide again
          </button>
        </>
      ) : (
        <button
          onClick={() => setShown(true)}
          className="mt-2 inline-flex items-center gap-2 rounded-full border border-mint/50 bg-mint/10 px-3.5 py-2 text-sm font-semibold whitespace-nowrap text-mint transition hover:bg-mint/20"
        >
          <svg viewBox="0 0 20 20" fill="currentColor" aria-hidden className="h-4 w-4">
            <path d="M10 4c4.5 0 7.6 3.6 8.7 5.4a1.2 1.2 0 0 1 0 1.2C17.6 12.4 14.5 16 10 16s-7.6-3.6-8.7-5.4a1.2 1.2 0 0 1 0-1.2C2.4 7.6 5.5 4 10 4Zm0 3a3 3 0 1 0 0 6 3 3 0 0 0 0-6Z" />
          </svg>
          Reveal diagnosis
        </button>
      )}
    </div>
  )
}

function Points({ title, items, good }: { title: string; items: string[]; good: boolean }) {
  if (!items.length) return null
  return (
    <div className="rounded-2xl border border-white/10 bg-navy-800/50 p-5">
      <h3 className={`font-semibold ${good ? 'text-mint' : 'text-rose'}`}>{title}</h3>
      <ul className="mt-3 space-y-2.5 text-sm text-white/80">
        {items.map((item) => (
          <li key={item} className="flex gap-3">
            <Mark kind={good ? 'found' : 'missedKey'} />
            <span>{item}</span>
          </li>
        ))}
      </ul>
    </div>
  )
}

const GROUP_LABELS: Record<string, string> = {
  opening: 'Opening',
  gathering_information: 'Gathering information',
  patient_perspective: 'Patient perspective',
  relationship: 'Relationship',
  structure_closing: 'Structure and closing',
}

function scoreTone(score: number) {
  return score >= 4 ? 'from-mint to-mint-soft' : score >= 3 ? 'from-amber-300 to-amber-200' : 'from-rose to-rose/70'
}

function CommunicationCard({ comm }: { comm: Communication }) {
  const labels = { ...GROUP_LABELS, ...comm.group_labels }
  return (
    <section className="rounded-2xl border border-white/10 bg-navy-800/50 p-2 backdrop-blur sm:p-3">
      <div className="flex flex-wrap items-baseline justify-between gap-2 px-3 pt-2 pb-1">
        <h2 className="flex flex-wrap items-center gap-2 text-lg font-semibold">
          Communication
          <span className="rounded-full bg-white/10 px-2.5 py-0.5 text-xs font-medium text-white/70">
            Scored 1–5 · 1 = lowest · 5 = best
          </span>
        </h2>
        <span className="text-xs text-white/40">
          {comm.fixed ? 'Placeholder scores (no LLM)' : 'Open a row to see why'}
        </span>
      </div>
      <div className="mt-1 divide-y divide-white/5">
        {Object.entries(comm.scores).map(([group, score]) => (
          <Drop
            key={group}
            summary={
              <>
                <span className="w-32 shrink-0 font-medium sm:w-48">{labels[group] ?? group}</span>
                {score === null ? (
                  <span className="flex-1 text-xs text-white/30">didn't come up</span>
                ) : (
                  // 1 (the minimum) is an almost empty bar, 5 a full one
                  <Bar fraction={Math.max(0.03, (score - 1) / 4)} tone={scoreTone(score)} />
                )}
                <span className="w-12 shrink-0 text-right text-sm font-semibold tabular-nums">
                  {score === null ? '–' : score.toFixed(1)}
                  <span className="font-normal text-white/40">/5</span>
                </span>
              </>
            }
          >
            <ul className="space-y-2.5 text-sm">
              {comm.checklist
                .filter((item) => item.group === group)
                .map((item) => (
                  <CheckRow key={item.id} item={item} />
                ))}
            </ul>
          </Drop>
        ))}
        {comm.emotion_moments.length > 0 && (
          <Drop
            summary={
              <>
                <span className="w-32 shrink-0 font-medium sm:w-48">Emotional cues</span>
                <span className="flex-1 text-sm text-white/50">
                  You picked up {comm.cues.handled} of {comm.cues.raised}
                </span>
              </>
            }
          >
            <ul className="space-y-2.5 text-sm">
              {comm.emotion_moments.map((m) => (
                <li key={m.turn} className="flex gap-3">
                  <Mark kind={m.handled ? 'found' : 'missedKey'} />
                  <div className="min-w-0">
                    <p className="text-white/85">
                      Patient felt <span className="font-medium">{m.patient_emotion.replace('_', ' ')}</span>
                      {m.cues.length > 0 && <span className="text-white/50 italic"> — “{m.cues.join(' … ')}”</span>}
                    </p>
                    {m.comment && <p className="text-xs text-white/45">{m.comment}</p>}
                  </div>
                </li>
              ))}
            </ul>
          </Drop>
        )}
      </div>
    </section>
  )
}

function CheckRow({ item }: { item: CheckItem }) {
  return (
    <li className="flex gap-3">
      <Mark kind={RATING_MARK[item.rating]} />
      <div className="min-w-0">
        <p className={item.rating === 'n_a' ? 'text-white/45' : 'text-white/85'}>
          {item.label ?? item.id.replaceAll('_', ' ')}
        </p>
        {item.comment && <p className="text-xs text-white/45">{item.comment}</p>}
      </div>
    </li>
  )
}

function FactItem({ fact, kind }: { fact: Fact; kind: MarkKind }) {
  return (
    <li className="flex gap-3">
      <Mark kind={kind} />
      <div className="min-w-0">
        <p className={kind === 'missed' ? 'text-white/50' : 'text-white/90'}>
          {fact.clinical} {fact.key && <KeyBadge />}
        </p>
        {fact.evidence && <p className="text-xs text-white/45 italic">“{fact.evidence}”</p>}
        {fact.missing && <p className="text-xs text-amber-300/90">Missing: {fact.missing}</p>}
      </div>
    </li>
  )
}

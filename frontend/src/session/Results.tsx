import { useState, type ReactNode } from 'react'
import type { CheckItem, Communication, Count, DiagnosisCheck, FactStatus, KeyPoint, Rating, Results, SessionInfo } from './api'
import { downloadTranscriptPdf, uniqueQuote } from './transcriptPdf'

// The consultation report. Top: the numbers that matter and the hidden diagnosis. Then the summary, what
// went well and what to improve, the 12-point communication checklist and the history coverage.
// Details sit in dropdowns, so the page stays short.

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
  const comm = r.communication?.total ? r.communication : null // older results used another format
  // History: only the key points (the key facts that matter for the diagnosis, summarised and grouped)
  const keyPoints = c.key_points ?? []
  const keyFound = keyPoints.filter((k) => k.status === 'covered').length
  const keyPartly = keyPoints.filter((k) => k.status === 'partial').length
  const tooShort = r.too_short === true
  const check = r.diagnosis_check ?? null
  const p = session.patient

  return (
    <div className="bg-aurora min-h-screen">
      <div className="mx-auto max-w-4xl px-4 py-6 sm:px-8 sm:py-10">
        <header className="flex flex-wrap items-end justify-between gap-3 border-b border-white/10 pb-5">
          <div>
            <p className="text-xs font-semibold tracking-widest text-mint uppercase">Consultation report</p>
            <h1 className="mt-1 text-2xl font-bold tracking-tight sm:text-3xl">
              {p.name}, {p.age_text ?? `${p.age} years`}
            </h1>
            <p className="mt-1 text-sm text-white/55">
              {r.turns} questions · {session.persona.label} patient
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            {r.conversation && r.conversation.length > 0 && (
              <button
                onClick={() => void downloadTranscriptPdf(r, session)}
                className="inline-flex items-center gap-2 rounded-full border border-white/20 px-4 py-2 text-sm font-medium text-white/80 transition hover:bg-white/5 hover:text-white"
              >
                <svg viewBox="0 0 20 20" fill="currentColor" aria-hidden className="h-4 w-4">
                  <path d="M10 2a1 1 0 0 1 1 1v8.6l2.3-2.3a1 1 0 1 1 1.4 1.4l-4 4a1 1 0 0 1-1.4 0l-4-4a1 1 0 1 1 1.4-1.4L9 11.6V3a1 1 0 0 1 1-1ZM4 15a1 1 0 0 1 1 1v1h10v-1a1 1 0 1 1 2 0v2a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1v-2a1 1 0 0 1 1-1Z" />
                </svg>
                Download transcript
              </button>
            )}
            <button
              onClick={onNext}
              className="rounded-full bg-mint px-6 py-2.5 text-sm font-semibold text-navy-950 transition hover:bg-mint-soft"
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

        <main className="animate-rise mt-6 space-y-5">
          {tooShort && <TooShort questions={r.turns} diagnosis={r.diagnosis} />}

          {!tooShort && (
          <div className={`grid gap-3 ${check ? 'sm:grid-cols-2 lg:grid-cols-4' : 'sm:grid-cols-3'}`}>
            <Stat
              label="Key points found"
              value={keyPoints.length ? `${keyFound}/${keyPoints.length}` : '–'}
              hint={!keyPoints.length ? 'Not defined for this case yet'
                : keyPartly ? `+ ${keyPartly} partly found` : 'what matters for the diagnosis'}
            />
            {comm && (
              <Stat
                label="Communication"
                value={comm.total.applicable ? `${comm.total.yes}/${comm.total.applicable}` : '–'}
                hint="Calgary-Cambridge points"
              />
            )}
            {check && <YourDiagnosisCard check={check} />}
            <DiagnosisCard diagnosis={r.diagnosis} />
          </div>
          )}

          {r.feedback_note && !tooShort && (
            <p className="rounded-xl bg-white/5 px-4 py-2 text-sm text-white/60">{r.feedback_note}</p>
          )}

          {!tooShort && f && (
            <div className="grid gap-3 sm:grid-cols-2">
              <Points title="What went well" items={f.strengths} good />
              <Points title="What to improve" items={f.improvements} good={false} />
            </div>
          )}

          {!tooShort && comm && <CommunicationCard comm={comm} />}

          {!tooShort && (
          <section className="rounded-2xl border border-white/10 bg-navy-800/50 p-5 backdrop-blur">
            <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
              <div className="flex flex-wrap items-center gap-2">
                <SectionTitle>Key points</SectionTitle>
                {keyPoints.length > 0 && (
                  <span className="text-sm text-white/60">
                    <span className="font-semibold text-white">{keyFound}</span> of {keyPoints.length} found
                  </span>
                )}
              </div>
              {keyPoints.length > 0 && <Legend />}
            </div>
            {r.coverage_method !== 'evidence' && keyPoints.length > 0 && (
              <p className="mt-1 text-xs text-white/40">Approximate: the patient's own tracking (mock mode or check failed).</p>
            )}
            {keyPoints.length ? (
              <ul className="mt-4 space-y-2 text-sm">
                {keyPoints.map((point) => (
                  <KeyPointItem key={point.label} point={point} />
                ))}
              </ul>
            ) : (
              <p className="mt-2 text-sm text-white/50">Key facts haven't been defined for this case yet, so the history isn't scored.</p>
            )}
          </section>
          )}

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

type MarkKind = 'found' | 'partly' | 'missedKey' | 'yes' | 'no' | 'na'
const MARKS: Record<MarkKind, { sign: string; className: string; title: string }> = {
  found: { sign: '✓', className: 'bg-mint text-navy-950', title: 'Found' },
  partly: { sign: '½', className: 'bg-amber-300 text-navy-950', title: 'Partly' },
  missedKey: { sign: '✗', className: 'bg-rose text-navy-950', title: 'Missed (key fact)' },
  yes: { sign: '✓', className: 'bg-mint text-navy-950', title: 'Yes' },
  no: { sign: '✗', className: 'bg-rose text-navy-950', title: 'No' },
  na: { sign: '–', className: 'border border-white/20 text-white/40', title: 'Did not apply' },
}
const RATING_MARK: Record<Rating, MarkKind> = { yes: 'yes', no: 'no', n_a: 'na' }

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

function SectionTitle({ children }: { children: ReactNode }) {
  return <h2 className="text-lg font-semibold tracking-tight">{children}</h2>
}

function Legend() {
  return (
    <span className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-white/50">
      {([['found', 'All found'], ['partly', 'Partly found'], ['missedKey', 'Missed']] as const).map(([k, text]) => (
        <span key={k} className="flex items-center gap-1.5">
          <Mark kind={k} /> {text}
        </span>
      ))}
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
      <p className="text-gradient mt-1 text-4xl font-bold tabular-nums">{value}</p>
      {hint && <p className="mt-1 text-xs text-white/40">{hint}</p>}
    </div>
  )
}

/** First letter upper case, the rest as written ("group A strep pharyngitis" -> "Group A strep pharyngitis"). */
function capitalise(text: string) {
  return text.charAt(0).toUpperCase() + text.slice(1)
}

const MIN_QUESTIONS = 3 // the same minimum as feedback.MIN_STUDENT_TURNS on the server

/** Shown instead of the scores when the student asked too few questions to evaluate. */
function TooShort({ questions, diagnosis }: { questions: number; diagnosis: string | null }) {
  return (
    <div className="grid gap-3 sm:grid-cols-3">
      <section className="flex gap-4 rounded-2xl border border-amber-300/30 bg-amber-300/10 p-5 sm:col-span-2">
        <span className="grid h-10 w-10 shrink-0 place-items-center rounded-full bg-amber-300 text-lg font-bold text-navy-950">
          !
        </span>
        <div>
          <h2 className="text-lg font-semibold">Too little conversation to give feedback</h2>
          <p className="mt-1 text-sm text-white/70">
            You asked {questions} {questions === 1 ? 'question' : 'questions'}. Ask the patient at least {MIN_QUESTIONS}{' '}
            questions to get feedback on your history taking, your communication and your diagnosis.
          </p>
        </div>
      </section>
      <DiagnosisCard diagnosis={diagnosis} />
    </div>
  )
}

const VERDICT: Record<DiagnosisCheck['verdict'], { text: string; mark: MarkKind; className: string }> = {
  correct: { text: 'Correct', mark: 'yes', className: 'text-mint' },
  partly: { text: 'Partly right', mark: 'partly', className: 'text-amber-300' },
  incorrect: { text: 'Incorrect', mark: 'no', className: 'text-rose' },
  not_stated: { text: 'Not given', mark: 'na', className: 'text-white/60' },
}

/** Did the student tell the patient the right diagnosis? Shows what they said, not the answer itself. */
function YourDiagnosisCard({ check }: { check: DiagnosisCheck }) {
  const v = VERDICT[check.verdict]
  return (
    <div className="rounded-2xl border border-white/10 bg-navy-800/40 p-5 backdrop-blur">
      <p className="text-sm text-white/50">Your diagnosis</p>
      <p className={`mt-1.5 flex items-center gap-2 text-2xl font-bold ${v.className}`}>
        <Mark kind={v.mark} />
        {v.text}
      </p>
      <p className="mt-1.5 text-xs text-white/50">
        {check.stated ? `You told the patient: “${capitalise(check.stated)}”` : 'You did not tell the patient what you think is wrong.'}
      </p>
    </div>
  )
}

function DiagnosisCard({ diagnosis }: { diagnosis: string | null }) {
  const [shown, setShown] = useState(false)
  return (
    <div className="rounded-2xl border border-white/10 bg-navy-800/40 p-5 backdrop-blur">
      <p className="text-sm text-white/50">Diagnosis</p>
      {shown ? (
        <p className="mt-1.5 text-base leading-snug font-semibold text-white">
          {diagnosis ? capitalise(diagnosis.trim()) : 'Not given for this case'}
        </p>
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

function shareTone({ yes, applicable }: Count) {
  const share = applicable ? yes / applicable : 0
  return share >= 0.75 ? 'from-mint to-mint-soft' : share >= 0.5 ? 'from-amber-300 to-amber-200' : 'from-rose to-rose/70'
}

function CommunicationCard({ comm }: { comm: Communication }) {
  return (
    <section className="rounded-2xl border border-white/10 bg-navy-800/50 p-2 backdrop-blur sm:p-3">
      <div className="flex flex-wrap items-center justify-between gap-2 px-3 pt-2 pb-1">
        <div className="flex flex-wrap items-center gap-2">
          <SectionTitle>Communication</SectionTitle>
          <span className="rounded-full bg-white/10 px-2.5 py-0.5 text-xs font-medium text-white/70">
            Calgary-Cambridge · 12 points
          </span>
        </div>
        <span className="text-sm text-white/60">
          {comm.fixed ? (
            'Placeholder (no LLM)'
          ) : (
            <>
              <span className="font-semibold text-white">{comm.total.yes}</span> of {comm.total.applicable} points
            </>
          )}
        </span>
      </div>
      <div className="mt-1 divide-y divide-white/5">
        {Object.entries(comm.group_labels).map(([group, label]) => {
          const count = comm.sections[group] ?? { yes: 0, applicable: 0 }
          return (
            <Drop
              key={group}
              summary={
                <>
                  <span className="w-36 shrink-0 font-medium sm:w-52">{label}</span>
                  {count.applicable ? (
                    <Bar fraction={count.yes / count.applicable} tone={shareTone(count)} />
                  ) : (
                    <span className="flex-1 text-xs text-white/30">did not apply</span>
                  )}
                  <span className="w-10 shrink-0 text-right text-sm font-semibold tabular-nums">
                    {count.applicable ? count.yes : '–'}
                    <span className="font-normal text-white/40">/{count.applicable}</span>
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
          )
        })}
      </div>
    </section>
  )
}

function CheckRow({ item }: { item: CheckItem }) {
  return (
    <li className="flex gap-3">
      <Mark kind={RATING_MARK[item.rating]} />
      <div className="min-w-0">
        <p className={item.rating === 'n_a' ? 'text-white/45' : 'text-white/85'}>{item.label}</p>
        {item.comment && <p className="text-xs text-white/45">{item.comment}</p>}
      </div>
    </li>
  )
}

const POINT_MARK: Record<FactStatus, MarkKind> = { covered: 'found', partial: 'partly', not_covered: 'missedKey' }
const FACT_SIGN: Record<FactStatus, { sign: string; className: string; title: string }> = {
  covered: { sign: '✓', className: 'text-mint', title: 'You found this' },
  partial: { sign: '½', className: 'text-amber-300', title: 'Partly found' },
  not_covered: { sign: '✗', className: 'text-rose', title: 'You missed this' },
}

/** One key point: its mark (✓ all of its facts came out, ½ some, ✗ none), how many came out, and each
 *  fact with its own small ✓/✗ and the patient's words, so a "partly" explains itself. */
function KeyPointItem({ point }: { point: KeyPoint }) {
  const facts = point.facts ?? []
  const many = facts.length > 1
  const partly = facts.filter((f) => f.status === 'partial').length
  return (
    <li className="rounded-xl border border-white/5 bg-white/[0.03] px-4 py-3">
      <div className="flex items-start gap-3">
        <Mark kind={POINT_MARK[point.status]} />
        <p className="min-w-0 flex-1 font-medium text-white/90">{capitalise(point.label)}</p>
        {many && point.found !== undefined && (
          <span className="shrink-0 text-xs text-white/50 tabular-nums">
            <span className="font-semibold text-white/80">{point.found}</span> of {point.total} found
            {partly > 0 && <span className="text-amber-300/90"> · {partly} partly</span>}
          </span>
        )}
      </div>
      {many ? (
        <ul className="mt-2 space-y-1.5 pl-8">
          {facts.map((fact) => {
            const s = FACT_SIGN[fact.status]
            return (
              <li key={fact.clinical} className="flex gap-2 text-xs">
                <span className={`w-3 shrink-0 font-bold ${s.className}`} title={s.title} aria-label={s.title}>
                  {s.sign}
                </span>
                <span className="min-w-0">
                  <span className={fact.status === 'not_covered' ? 'text-white/50' : 'text-white/75'}>
                    {capitalise(fact.clinical)}
                  </span>
                  {fact.status !== 'not_covered' && fact.evidence && (
                    <span className="text-white/40 italic"> — “{uniqueQuote(fact.evidence)}”</span>
                  )}
                </span>
              </li>
            )
          })}
        </ul>
      ) : (
        point.status !== 'not_covered' &&
        point.evidence.length > 0 && <p className="mt-1 pl-8 text-xs text-white/40 italic">“{uniqueQuote(point.evidence[0])}”</p>
      )}
    </li>
  )
}

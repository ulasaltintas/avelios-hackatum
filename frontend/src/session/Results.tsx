import { useState, type ReactNode } from 'react'
import Icon from '../Icon'
import type { CheckItem, Communication, Count, DiagnosisCheck, FactStatus, KeyPoint, Rating, Results, SessionInfo } from './api'
import { downloadTranscriptPdf, uniqueQuote } from './transcriptPdf'

// The consultation report. Top: the numbers that matter and the hidden diagnosis. Then the summary, what
// went well and what to improve, the 12-point communication checklist and the history coverage.
// Details sit in dropdowns, so the page stays short.

export default function ResultsView({
  results: r,
  session,
  previous = null,
  onNext,
  onRetry,
  onEditPreferences,
  onHome,
}: {
  results: Results
  session: SessionInfo
  previous?: { results: Results; attempt: number; comparedTo?: number } | null // the last attempt with a report ("Try again")
  onNext: () => void
  onRetry: () => void
  onEditPreferences: () => void
  onHome: () => void
}) {
  const c = r.coverage
  const f = r.feedback
  const comm = r.communication?.total ? r.communication : null // older results used another format
  // History: only the key points (the key facts that matter for the diagnosis, summarised and grouped)
  const keyPoints = c.key_points ?? []
  const keyFound = keyScore(keyPoints) // partly found counts half
  const keyPartly = keyPoints.filter((k) => k.status === 'partial').length
  const tooShort = r.too_short === true
  const check = r.diagnosis_check ?? null
  const p = session.patient

  return (
    <div className="bg-aurora min-h-screen">
      <div className="mx-auto max-w-4xl px-4 py-6 sm:px-8 sm:py-10">
        <header className="flex flex-wrap items-end justify-between gap-3 border-b border-white/10 pb-5">
          <div>
            <h1 className="text-2xl font-bold sm:text-3xl">
              {p.name}, {p.age_text ?? `${p.age} years`}
            </h1>
            <p className="mt-1 text-sm text-white/55">
              {previous && <span className="font-semibold text-mint">Attempt {previous.attempt + 1} · </span>}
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
              onClick={onRetry}
              className="rounded-full border border-mint/50 px-5 py-2 text-sm font-semibold text-mint transition hover:bg-mint/10"
            >
              Try again with {p.name.split(' ')[0]}
            </button>
            <button
              onClick={onNext}
              className="rounded-full bg-mint px-6 py-2.5 text-sm font-semibold text-navy-950 transition hover:bg-mint-soft"
            >
              Next patient
            </button>
            <button
              onClick={onHome}
              title="Back to the start screen"
              className="rounded-full px-4 py-2 text-sm font-medium text-white/70 transition hover:bg-white/5 hover:text-white"
            >
              Home
            </button>
            <button
              onClick={onEditPreferences}
              className="rounded-full px-4 py-2 text-sm font-medium text-white/70 transition hover:bg-white/5 hover:text-white"
            >
              Preferences
            </button>
          </div>
        </header>

        <main className="mt-6 space-y-5">
          {previous && !tooShort && !previous.results.too_short && (
            <Progress before={previous.results} now={r} attempt={previous.attempt + 1} from={previous.comparedTo ?? previous.attempt} />
          )}
          {tooShort && <TooShort questions={r.turns} diagnosis={r.diagnosis} />}

          {!tooShort && (
          <div className="grid gap-3 sm:grid-cols-3">
            <Stat
              label="Key points found"
              value={keyPoints.length ? `${formatScore(keyFound)}/${keyPoints.length}` : '–'}
              hint={!keyPoints.length ? 'Not defined for this case yet'
                : keyPartly ? `incl. ${keyPartly} partly found (0.5 each)` : 'what matters for the diagnosis'}
            />
            {comm && (
              <Stat
                label="Communication"
                value={comm.total.applicable ? `${comm.total.yes}/${comm.total.applicable}` : '–'}
                hint="Calgary-Cambridge points"
              />
            )}
            <DiagnosisCard diagnosis={r.diagnosis} check={check} />
          </div>
          )}

          {r.feedback_note && !tooShort && (
            <p className="rounded-xl bg-white/5 px-4 py-2 text-sm text-white/60">{r.feedback_note}</p>
          )}

          {!tooShort && f && (
            <div className="grid gap-3 sm:grid-cols-2">
              <Points title="What went well" items={f.strengths} good />
              <Points title="What to improve" items={f.improvements} good={false} examples={f.try_saying} />
            </div>
          )}

          {!tooShort && comm && <CommunicationCard comm={comm} />}

          {!tooShort && (
          <section className="rounded-2xl border border-white/10 bg-navy-800/50 p-5">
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
              <p className="mt-1 text-xs text-white/60">Approximate: the patient's own tracking (mock mode or check failed).</p>
            )}
            {keyPoints.length ? (
              <ul className="mt-4 space-y-2 text-sm">
                {keyPoints.map((point) => (
                  <KeyPointItem key={point.label} point={point} />
                ))}
              </ul>
            ) : (
              <p className="mt-2 text-sm text-white/65">Key facts haven't been defined for this case yet, so the history isn't scored.</p>
            )}
          </section>
          )}

          <p className="px-1 text-xs leading-relaxed text-white/60">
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
const MARKS: Record<MarkKind, { sign: ReactNode; className: string; title: string }> = {
  found: { sign: <Icon name="check" className="h-3.5 w-3.5" />, className: 'bg-mint text-navy-950', title: 'Found' },
  partly: { sign: '½', className: 'bg-amber-300 text-navy-950', title: 'Partly' },
  missedKey: { sign: <Icon name="cross" className="h-3.5 w-3.5" />, className: 'bg-rose text-navy-950', title: 'Missed (key fact)' },
  yes: { sign: <Icon name="check" className="h-3.5 w-3.5" />, className: 'bg-mint text-navy-950', title: 'Yes' },
  no: { sign: <Icon name="cross" className="h-3.5 w-3.5" />, className: 'bg-rose text-navy-950', title: 'No' },
  na: { sign: '–', className: 'border border-white/20 text-white/60', title: 'Did not apply' },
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
    <span className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-white/65">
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
    <svg viewBox="0 0 20 20" fill="currentColor" aria-hidden className="h-4 w-4 shrink-0 text-white/60 transition group-open:rotate-90">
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
    <div className="rounded-2xl border border-white/10 bg-navy-800/40 p-5">
      <p className="text-sm text-white/65">{label}</p>
      <p className="text-gradient mt-1 text-4xl font-bold tabular-nums">{value}</p>
      {hint && <p className="mt-1 text-xs text-white/60">{hint}</p>}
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

/** The diagnosis, in one card. With a check of what the student told the patient: "Correct" shows the
 *  diagnosis right away; otherwise the verdict (Incorrect, Partly right, Not given) and a reveal button.
 *  Without a check (too short, older results): just the reveal button. */
function DiagnosisCard({ diagnosis, check = null }: { diagnosis: string | null; check?: DiagnosisCheck | null }) {
  const [shown, setShown] = useState(false)
  const v = check ? VERDICT[check.verdict] : null
  const answer = diagnosis ? capitalise(diagnosis.trim()) : 'Not given for this case'
  return (
    <div className="rounded-2xl border border-white/10 bg-navy-800/40 p-5">
      <p className="text-sm text-white/65">Diagnosis</p>
      {v && (
        <p className={`mt-1.5 flex items-center gap-2 text-2xl font-bold ${v.className}`}>
          <Mark kind={v.mark} />
          {v.text}
        </p>
      )}
      {check?.verdict === 'correct' || shown ? (
        <p className="mt-1.5 text-base leading-snug font-semibold text-white">{answer}</p>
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

function Points({ title, items, good, examples = [] }: { title: string; items: string[]; good: boolean; examples?: string[] }) {
  if (!items.length) return null
  return (
    <div className="rounded-2xl border border-white/10 bg-navy-800/50 p-5">
      <h3 className={`font-semibold ${good ? 'text-mint' : 'text-rose'}`}>{title}</h3>
      <ul className="mt-3 space-y-2.5 text-sm text-white/80">
        {items.map((item, i) => (
          <li key={item} className="flex gap-3">
            <Mark kind={good ? 'found' : 'missedKey'} />
            <div className="min-w-0 flex-1">
              <span>{item}</span>
              {examples[i] && <TrySaying text={examples[i]} />}
            </div>
          </li>
        ))}
      </ul>
    </div>
  )
}

// An example of how it could sound: the exact words the student could say next time.
function TrySaying({ text }: { text: string }) {
  return (
    <div className="mt-2 rounded-xl border border-mint/20 bg-mint/5 px-3 py-2">
      <p className="text-white/85">
        <span className="mr-1 font-semibold text-mint">Try saying:</span>
        <span className="italic">“{text}”</span>
      </p>
    </div>
  )
}

/** Key-point score: a point found in full counts 1, partly found 0.5, missed 0. */
function keyScore(points: { status: FactStatus }[]): number {
  return points.reduce((sum, k) => sum + (k.status === 'covered' ? 1 : k.status === 'partial' ? 0.5 : 0), 0)
}

/** 2.5 -> "2.5", 3 -> "3" */
function formatScore(n: number): string {
  return Number.isInteger(n) ? `${n}` : n.toFixed(1)
}

// "Try again": what changed since the last attempt with this patient.
function Progress({ before, now, attempt, from }: { before: Results; now: Results; attempt: number; from: number }) {
  const kp = (r: Results) => r.coverage.key_points ?? []
  const found = (r: Results) => keyScore(kp(r))
  const comm = (r: Results) => (r.communication?.total ? r.communication : null)
  const verdict: Record<string, string> = { correct: 'Correct', partly: 'Partly right', incorrect: 'Incorrect', not_stated: 'Not given' }
  const dx = (r: Results) => (r.diagnosis_check ? verdict[r.diagnosis_check.verdict] : null)
  const was = new Map((comm(before)?.checklist ?? []).map((c) => [c.id, c.rating]))
  const fixed = (comm(now)?.checklist ?? []).filter((c) => was.get(c.id) === 'no' && c.rating === 'yes')
  const slipped = (comm(now)?.checklist ?? []).filter((c) => was.get(c.id) === 'yes' && c.rating === 'no')
  const wasFound = new Set(kp(before).filter((k) => k.status === 'covered').map((k) => k.label))
  const newlyFound = kp(now).filter((k) => k.status === 'covered' && !wasFound.has(k.label))
  const rows: { label: string; from: string; to: string; delta: number }[] = []
  const cb = comm(before), cn = comm(now)
  if (cb && cn) rows.push({ label: 'Communication', from: `${cb.total.yes}/${cb.total.applicable}`, to: `${cn.total.yes}/${cn.total.applicable}`, delta: cn.total.yes - cb.total.yes })
  if (kp(now).length) rows.push({ label: 'Key points', from: `${formatScore(found(before))}/${kp(before).length}`, to: `${formatScore(found(now))}/${kp(now).length}`, delta: found(now) - found(before) })
  const db = dx(before), dn = dx(now)
  const rank = (v: string | null) => ['Not given', 'Incorrect', 'Partly right', 'Correct'].indexOf(v ?? '')
  if (db && dn) rows.push({ label: 'Diagnosis', from: db, to: dn, delta: rank(dn) - rank(db) })
  const tone = (d: number) => (d > 0 ? 'text-mint' : d < 0 ? 'text-rose' : 'text-white/65')
  return (
    <section className="rounded-2xl border border-mint/30 bg-mint/[0.06] p-5">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-lg font-semibold">Your progress</h2>
        <span className="text-sm text-white/55">Attempt {from} → attempt {attempt}</span>
      </div>
      <div className="mt-3 grid gap-3 sm:grid-cols-3">
        {rows.map((row) => (
          <div key={row.label} className="rounded-xl bg-navy-900/50 px-4 py-3">
            <p className="text-xs text-white/55">{row.label}</p>
            <p className="mt-1 text-lg font-semibold">
              <span className="text-white/60">{row.from}</span>
              <span className="mx-2 text-white/35">→</span>
              <span className={tone(row.delta)}>{row.to}</span>
              {row.delta !== 0 && row.label !== 'Diagnosis' && (
                <span className={`ml-2 text-sm ${tone(row.delta)}`}>{row.delta > 0 ? `+${formatScore(row.delta)}` : `−${formatScore(-row.delta)}`}</span>
              )}
            </p>
          </div>
        ))}
      </div>
      {(fixed.length > 0 || newlyFound.length > 0 || slipped.length > 0) && (
        <ul className="mt-4 space-y-1.5 text-sm">
          {fixed.map((c) => (
            <li key={c.id} className="flex gap-2.5"><Mark kind="found" /><span><span className="text-white/90">{c.label}</span> <span className="text-white/60">· done this time</span></span></li>
          ))}
          {newlyFound.map((k) => (
            <li key={k.label} className="flex gap-2.5"><Mark kind="found" /><span><span className="text-white/90">{k.label}</span> <span className="text-white/60">· found this time</span></span></li>
          ))}
          {slipped.map((c) => (
            <li key={c.id} className="flex gap-2.5"><Mark kind="missedKey" /><span><span className="text-white/90">{c.label}</span> <span className="text-white/60">· done last time, missed now</span></span></li>
          ))}
        </ul>
      )}
    </section>
  )
}

function shareTone({ yes, applicable }: Count) {
  const share = applicable ? yes / applicable : 0
  return share >= 0.75 ? 'from-mint to-mint-soft' : share >= 0.5 ? 'from-amber-300 to-amber-200' : 'from-rose to-rose/70'
}

function CommunicationCard({ comm }: { comm: Communication }) {
  return (
    <section className="rounded-2xl border border-white/10 bg-navy-800/50 p-2 sm:p-3">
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
                    <span className="font-normal text-white/60">/{count.applicable}</span>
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
        <p className={item.rating === 'n_a' ? 'text-white/60' : 'text-white/85'}>{item.label}</p>
        {item.comment && <p className="text-xs text-white/60">{item.comment}</p>}
      </div>
    </li>
  )
}

const POINT_MARK: Record<FactStatus, MarkKind> = { covered: 'found', partial: 'partly', not_covered: 'missedKey' }
const FACT_SIGN: Record<FactStatus, { sign: ReactNode; className: string; title: string }> = {
  covered: { sign: <Icon name="check" className="h-3.5 w-3.5" />, className: 'text-mint', title: 'You found this' },
  partial: { sign: '½', className: 'text-amber-300', title: 'Partly found' },
  not_covered: { sign: <Icon name="cross" className="h-3.5 w-3.5" />, className: 'text-rose', title: 'You missed this' },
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
          <span className="shrink-0 text-xs text-white/65 tabular-nums">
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
                  <span className={fact.status === 'not_covered' ? 'text-white/65' : 'text-white/75'}>
                    {capitalise(fact.clinical)}
                  </span>
                  {fact.status !== 'not_covered' && fact.evidence && (
                    <span className="text-white/60 italic">: “{uniqueQuote(fact.evidence)}”</span>
                  )}
                </span>
              </li>
            )
          })}
        </ul>
      ) : (
        point.status !== 'not_covered' &&
        point.evidence.length > 0 && <p className="mt-1 pl-8 text-xs text-white/60 italic">“{uniqueQuote(point.evidence[0])}”</p>
      )}
    </li>
  )
}

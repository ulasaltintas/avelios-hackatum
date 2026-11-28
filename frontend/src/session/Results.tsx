import { useState } from 'react'
import type { Results, SessionInfo } from './api'

// The results screen: which facts the student uncovered (checked against the transcript) and the
// teacher's written feedback. Same look as the onboarding.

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
  const [shown, setShown] = useState(false)
  const c = r.coverage
  const f = r.feedback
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

        <main className="animate-rise mt-8 space-y-6">
          <div className="grid gap-3 sm:grid-cols-3">
            <Stat label="Key facts found" value={c.key_percent} />
            <Stat label="All facts found" value={c.percent} />
            <div className="rounded-2xl border border-white/10 bg-navy-800/40 p-5 backdrop-blur">
              <p className="text-sm text-white/50">Diagnosis</p>
              {shown ? (
                <p className="mt-1 font-semibold text-mint">{r.diagnosis || 'Not given for this case.'}</p>
              ) : (
                <button onClick={() => setShown(true)} className="mt-1 text-sm font-medium text-mint hover:text-mint-soft">
                  Reveal
                </button>
              )}
            </div>
          </div>

          <p className="text-sm text-white/50">
            {r.coverage_method === 'evidence'
              ? 'Every fact was checked against what you asked: ✓ fully said, ◐ partly said (half credit), ✗ never came up.'
              : "Approximate: based on the patient's own tracking during the talk (mock mode, or the check failed)."}
          </p>
          {r.feedback_note && <p className="rounded-xl bg-white/5 px-4 py-2 text-sm text-white/60">{r.feedback_note}</p>}

          {c.missed_key.length > 0 && <Card title="Key facts you didn't uncover" items={c.missed_key} tone="rose" />}
          {(c.partial_key ?? []).length > 0 && (
            <Card
              title="Key facts you only partly uncovered"
              items={(c.partial_key ?? []).map((x) => `${x.clinical}${x.missing ? ` (missing: ${x.missing})` : ''}`)}
              tone="amber"
            />
          )}

          {f && (
            <>
              <div className="rounded-2xl border border-white/10 bg-navy-800/50 p-6 backdrop-blur">
                <h2 className="font-semibold text-mint">Your teacher's feedback</h2>
                <p className="mt-2 text-white/80">{f.overall}</p>
              </div>
              <div className="grid gap-3 sm:grid-cols-2">
                <Card title="What went well" items={f.strengths} tone="mint" />
                <Card title="What to improve" items={f.improvements} tone="amber" />
                <Card
                  title="Communication"
                  items={[
                    `Open questions: ${f.communication.open_questions}`,
                    `Empathy: ${f.communication.empathy}`,
                    `Structure: ${f.communication.structure}`,
                    `Jargon you used: ${f.communication.jargon_used.join(', ') || 'none'}`,
                  ]}
                  tone="azure"
                />
                <Card title="Diagnoses your history points to" items={f.likely_diagnoses_from_history} tone="azure" />
              </div>
            </>
          )}

          <div className="divide-y divide-white/10 rounded-2xl border border-white/10 bg-navy-800/50 backdrop-blur">
            {c.categories.map((cat) => {
              const partial = cat.partial ?? []
              const total = cat.found.length + partial.length + cat.missed.length
              const score = total ? (cat.found.length + partial.length / 2) / total : 0
              return (
                <details key={cat.category} className="px-5 py-4">
                  <summary className="flex cursor-pointer items-center gap-4">
                    <span className="w-40 shrink-0 font-semibold capitalize">{cat.category}</span>
                    <span className="h-1.5 flex-1 overflow-hidden rounded-full bg-white/10">
                      <span
                        className="block h-full rounded-full bg-gradient-to-r from-mint to-azure"
                        style={{ width: `${Math.round(score * 100)}%` }}
                      />
                    </span>
                    <span className="w-20 shrink-0 text-right text-sm text-white/50">
                      {cat.found.length}
                      {partial.length ? ` +${partial.length}◐` : ''} of {total}
                    </span>
                  </summary>
                  <ul className="mt-3 space-y-1.5 text-sm">
                    {cat.found.map((x) => (
                      <Fact key={x.clinical} mark="✓" fact={x} className="text-mint" />
                    ))}
                    {partial.map((x) => (
                      <Fact key={x.clinical} mark="◐" fact={x} className="text-amber-300" />
                    ))}
                    {cat.missed.map((x) => (
                      <Fact key={x.clinical} mark="✗" fact={x} className={x.key ? 'font-semibold text-rose' : 'text-white/40'} />
                    ))}
                  </ul>
                </details>
              )
            })}
          </div>
        </main>
      </div>
    </div>
  )
}

function Stat({ label, value }: { label: string; value: number | null }) {
  return (
    <div className="rounded-2xl border border-white/10 bg-navy-800/40 p-5 backdrop-blur">
      <p className="text-sm text-white/50">{label}</p>
      <p className="text-gradient mt-1 text-4xl font-bold">{value === null ? '–' : `${Math.round(value)}%`}</p>
    </div>
  )
}

const TONES = {
  mint: 'border-mint/30 bg-mint/10 text-mint-soft',
  amber: 'border-amber-300/30 bg-amber-300/10 text-amber-100',
  rose: 'border-rose/30 bg-rose/10 text-rose',
  azure: 'border-azure/40 bg-azure/10 text-sky-100',
}

function Card({ title, items, tone }: { title: string; items: string[]; tone: keyof typeof TONES }) {
  if (!items.length) return null
  return (
    <div className={`rounded-2xl border p-5 ${TONES[tone]}`}>
      <h3 className="font-semibold">{title}</h3>
      <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-white/80">
        {items.map((i) => (
          <li key={i}>{i}</li>
        ))}
      </ul>
    </div>
  )
}

function Fact({
  mark,
  fact,
  className,
}: {
  mark: string
  fact: { clinical: string; key?: boolean; evidence?: string; missing?: string }
  className: string
}) {
  return (
    <li className={className}>
      {mark} {fact.clinical}
      {fact.key ? ' (key)' : ''}
      {fact.evidence && <span className="block pl-5 text-xs text-white/45 italic">“{fact.evidence}”</span>}
      {fact.missing && <span className="block pl-5 text-xs text-amber-300/80">missing: {fact.missing}</span>}
    </li>
  )
}

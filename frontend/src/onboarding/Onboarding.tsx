import { useState } from 'react'
import {
  DEFAULT_PREFERENCES,
  DIFFICULTIES,
  PERSONALITIES,
  SKILLS,
  SPECIALTIES,
  STUDY_STAGES,
  type Option,
  type Preferences,
} from './options'

const STEPS = ['welcome', 'stage', 'specialties', 'skills', 'personality', 'done'] as const
type Step = (typeof STEPS)[number]

type Props = {
  initial?: Preferences | null
  onComplete: (prefs: Preferences) => void
}

export default function Onboarding({ initial, onComplete }: Props) {
  const [step, setStep] = useState<Step>('welcome')
  const [prefs, setPrefs] = useState<Preferences>(initial ?? DEFAULT_PREFERENCES)

  const index = STEPS.indexOf(step)
  const next = () => setStep(STEPS[Math.min(index + 1, STEPS.length - 1)])
  const back = () => setStep(STEPS[Math.max(index - 1, 0)])

  const toggle = (key: 'specialties' | 'skills' | 'personalities', id: string) =>
    setPrefs((p) => ({
      ...p,
      [key]: p[key].includes(id) ? p[key].filter((x) => x !== id) : [...p[key], id],
    }))

  const selectAll = (key: 'specialties' | 'skills' | 'personalities', options: Option[]) =>
    setPrefs((p) => ({
      ...p,
      [key]: p[key].length === options.length ? [] : options.map((o) => o.id),
    }))

  if (step === 'welcome') return <Welcome onStart={next} />

  const canContinue =
    (step === 'stage' && prefs.stage !== null) ||
    (step === 'specialties' && prefs.specialties.length > 0) ||
    (step === 'skills' && prefs.skills.length > 0) ||
    step === 'personality' ||
    step === 'done'

  return (
    <div className="bg-aurora min-h-screen">
      <div className="mx-auto flex min-h-screen max-w-4xl flex-col px-4 py-6 sm:px-8 sm:py-10">
        <header className="flex items-center justify-between">
          <Wordmark />
          <span className="text-sm text-white/50">
            {step === 'done' ? 'Ready' : `Step ${index} of ${STEPS.length - 2}`}
          </span>
        </header>

        <Progress value={Math.min(index, STEPS.length - 2) / (STEPS.length - 2)} />

        <main key={step} className="animate-rise flex-1 py-8 sm:py-12">
          {step === 'stage' && (
            <Section
              title="Where are you in your training?"
              subtitle="We'll match how much your patient gives away to your level."
            >
              <div className="grid gap-3 sm:grid-cols-2">
                {STUDY_STAGES.map((o) => (
                  <Choice
                    key={o.id}
                    option={o}
                    selected={prefs.stage === o.id}
                    onClick={() => setPrefs((p) => ({ ...p, stage: o.id }))}
                    radio
                  />
                ))}
              </div>
            </Section>
          )}

          {step === 'specialties' && (
            <Section
              title="Which patients do you want to meet?"
              subtitle="Pick as many as you like. Patients describe how they feel, not their diagnosis."
              action={
                <SelectAll
                  all={prefs.specialties.length === SPECIALTIES.length}
                  onClick={() => selectAll('specialties', SPECIALTIES)}
                />
              }
            >
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                {SPECIALTIES.map((o) => (
                  <Choice
                    key={o.id}
                    option={o}
                    selected={prefs.specialties.includes(o.id)}
                    onClick={() => toggle('specialties', o.id)}
                    italicHint
                  />
                ))}
              </div>
            </Section>
          )}

          {step === 'skills' && (
            <Section
              title="What do you want to practise?"
              subtitle="We'll shape each conversation around these skills."
              action={
                <SelectAll
                  all={prefs.skills.length === SKILLS.length}
                  onClick={() => selectAll('skills', SKILLS)}
                />
              }
            >
              <div className="grid gap-3 sm:grid-cols-2">
                {SKILLS.map((o) => (
                  <Choice
                    key={o.id}
                    option={o}
                    selected={prefs.skills.includes(o.id)}
                    onClick={() => toggle('skills', o.id)}
                  />
                ))}
              </div>
            </Section>
          )}

          {step === 'personality' && (
            <div className="space-y-12">
              <Section
                title="Who would you like to talk to?"
                subtitle="Optional. Leave empty and we'll surprise you with a mix."
                action={
                  <SelectAll
                    all={prefs.personalities.length === PERSONALITIES.length}
                    onClick={() => selectAll('personalities', PERSONALITIES)}
                  />
                }
              >
                <div className="flex flex-wrap gap-2">
                  {PERSONALITIES.map((o) => (
                    <Chip
                      key={o.id}
                      option={o}
                      selected={prefs.personalities.includes(o.id)}
                      onClick={() => toggle('personalities', o.id)}
                    />
                  ))}
                </div>
              </Section>

              <Section title="How hard should it be?">
                <div className="grid gap-3 sm:grid-cols-3">
                  {DIFFICULTIES.map((o) => (
                    <Choice
                      key={o.id}
                      option={o}
                      selected={prefs.difficulty === o.id}
                      onClick={() => setPrefs((p) => ({ ...p, difficulty: o.id }))}
                      radio
                    />
                  ))}
                </div>
              </Section>
            </div>
          )}

          {step === 'done' && <Summary prefs={prefs} />}
        </main>

        <footer className="flex items-center justify-between gap-3 border-t border-white/10 pt-6">
          <button
            onClick={back}
            className="rounded-full px-5 py-2.5 text-sm font-medium text-white/70 transition hover:bg-white/5 hover:text-white"
          >
            Back
          </button>
          {step === 'done' ? (
            <PrimaryButton onClick={() => onComplete(prefs)}>Meet your first patient</PrimaryButton>
          ) : (
            <PrimaryButton onClick={next} disabled={!canContinue}>
              Continue
            </PrimaryButton>
          )}
        </footer>
      </div>
    </div>
  )
}

function Welcome({ onStart }: { onStart: () => void }) {
  return (
    <div className="bg-aurora flex min-h-screen flex-col">
      <header className="mx-auto w-full max-w-6xl px-4 py-6 sm:px-8">
        <Wordmark />
      </header>

      <main className="mx-auto flex w-full max-w-6xl flex-1 flex-col justify-center px-4 pb-16 sm:px-8">
        <div className="animate-rise max-w-3xl">
          <p className="mb-5 inline-flex items-center gap-2 rounded-full border border-mint/30 bg-mint/10 px-3 py-1 text-xs font-medium tracking-wide text-mint uppercase">
            <span className="h-1.5 w-1.5 rounded-full bg-mint" />
            Always ready to talk
          </p>
          <h1 className="text-4xl leading-[1.05] font-bold tracking-tight sm:text-6xl lg:text-7xl">
            Your patient is <span className="text-gradient">waiting</span>.
          </h1>
          <p className="mt-6 max-w-xl text-lg text-white/70 sm:text-xl">
            Practise history taking with virtual patients who talk back, worry, downplay and only tell
            the full story when you ask the right questions. Any time, as often as you want.
          </p>

          <div className="mt-10 flex flex-wrap items-center gap-4">
            <PrimaryButton onClick={onStart} large>
              Get started
            </PrimaryButton>
            <span className="text-sm text-white/50">Takes about a minute</span>
          </div>
        </div>

        <div className="animate-rise mt-16 grid gap-4 sm:grid-cols-3" style={{ animationDelay: '0.15s' }}>
          <Feature title="Real voice" text="Speak naturally. Interrupt, pause, change topic." />
          <Feature title="Real personalities" text="Two patients with the same illness never feel the same." />
          <Feature title="Facts on request" text="Nothing is handed to you. Ask well, learn more." />
        </div>
      </main>
    </div>
  )
}

function Summary({ prefs }: { prefs: Preferences }) {
  const label = (list: { id: string; label: string }[], ids: string[]) =>
    ids.map((id) => list.find((o) => o.id === id)?.label ?? id)

  const rows: [string, string[]][] = [
    ['Training', label(STUDY_STAGES, prefs.stage ? [prefs.stage] : [])],
    ['Patients', label(SPECIALTIES, prefs.specialties)],
    ['Skills', label(SKILLS, prefs.skills)],
    ['Personalities', prefs.personalities.length ? label(PERSONALITIES, prefs.personalities) : ['Surprise me']],
    ['Difficulty', label(DIFFICULTIES, [prefs.difficulty])],
  ]

  return (
    <Section title="You're all set." subtitle="Here's your practice profile. You can change it any time.">
      <div className="flex flex-col items-start gap-8 sm:flex-row sm:items-center">
        <VoiceWave />
        <dl className="w-full divide-y divide-white/10 rounded-2xl border border-white/10 bg-navy-800/50 backdrop-blur">
          {rows.map(([k, v]) => (
            <div key={k} className="flex flex-col gap-2 px-5 py-4 sm:flex-row sm:gap-6">
              <dt className="w-32 shrink-0 text-sm text-white/50">{k}</dt>
              <dd className="flex flex-wrap gap-1.5">
                {v.map((x) => (
                  <span key={x} className="rounded-full bg-mint/10 px-2.5 py-0.5 text-sm text-mint-soft">
                    {x}
                  </span>
                ))}
              </dd>
            </div>
          ))}
        </dl>
      </div>
    </Section>
  )
}

/* ---------- building blocks ---------- */

function Wordmark() {
  return (
    <div className="flex items-center gap-2.5">
      <div className="grid h-8 w-8 place-items-center rounded-lg bg-gradient-to-br from-mint to-azure text-sm font-black text-navy-950">
        V
      </div>
      <span className="text-lg font-bold tracking-tight">VIP</span>
      <span className="hidden text-sm text-white/40 sm:inline">Virtual Interview Patient</span>
    </div>
  )
}

function Progress({ value }: { value: number }) {
  return (
    <div className="mt-6 h-1 w-full overflow-hidden rounded-full bg-white/10">
      <div
        className="h-full rounded-full bg-gradient-to-r from-mint to-azure transition-all duration-500"
        style={{ width: `${Math.max(value, 0.04) * 100}%` }}
      />
    </div>
  )
}

function Section({
  title,
  subtitle,
  action,
  children,
}: {
  title: string
  subtitle?: string
  action?: React.ReactNode
  children: React.ReactNode
}) {
  return (
    <section>
      <div className="mb-6 flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="text-2xl font-bold tracking-tight sm:text-3xl">{title}</h2>
          {subtitle && <p className="mt-2 text-white/60">{subtitle}</p>}
        </div>
        {action}
      </div>
      {children}
    </section>
  )
}

function Choice({
  option,
  selected,
  onClick,
  radio,
  italicHint,
}: {
  option: { label: string; hint: string }
  selected: boolean
  onClick: () => void
  radio?: boolean
  italicHint?: boolean
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={selected}
      className={`group flex items-start gap-3 rounded-2xl border p-4 text-left transition ${
        selected
          ? 'border-mint/70 bg-mint/10 shadow-[0_0_0_1px_rgb(29_233_182/0.4),0_8px_30px_-10px_rgb(29_233_182/0.5)]'
          : 'border-white/10 bg-navy-800/40 hover:border-white/25 hover:bg-navy-800/70'
      }`}
    >
      <span
        className={`mt-0.5 grid h-5 w-5 shrink-0 place-items-center border transition ${
          radio ? 'rounded-full' : 'rounded-md'
        } ${selected ? 'border-mint bg-mint text-navy-950' : 'border-white/30'}`}
      >
        {selected && (
          <svg viewBox="0 0 16 16" className="h-3 w-3" fill="none" stroke="currentColor" strokeWidth="2.5">
            <path d="M3.5 8.5l3 3 6-7" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        )}
      </span>
      <span>
        <span className="block font-semibold">{option.label}</span>
        <span className={`mt-0.5 block text-sm text-white/55 ${italicHint ? 'italic' : ''}`}>{option.hint}</span>
      </span>
    </button>
  )
}

function Chip({ option, selected, onClick }: { option: Option; selected: boolean; onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={selected}
      title={option.hint}
      className={`rounded-full border px-4 py-2 text-sm transition ${
        selected
          ? 'border-mint bg-mint text-navy-950 font-semibold'
          : 'border-white/15 bg-navy-800/40 text-white/80 hover:border-white/35'
      }`}
    >
      {option.label}
      <span className={`ml-2 hidden sm:inline ${selected ? 'text-navy-950/60' : 'text-white/40'}`}>
        {option.hint}
      </span>
    </button>
  )
}

function SelectAll({ all, onClick }: { all: boolean; onClick: () => void }) {
  return (
    <button type="button" onClick={onClick} className="text-sm font-medium text-mint hover:text-mint-soft">
      {all ? 'Clear all' : 'Select all'}
    </button>
  )
}

function PrimaryButton({
  children,
  onClick,
  disabled,
  large,
}: {
  children: React.ReactNode
  onClick: () => void
  disabled?: boolean
  large?: boolean
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      className={`rounded-full bg-mint font-semibold text-navy-950 shadow-[0_10px_40px_-10px_rgb(29_233_182/0.7)] transition hover:bg-mint-soft disabled:cursor-not-allowed disabled:opacity-35 disabled:shadow-none ${
        large ? 'px-8 py-4 text-base' : 'px-6 py-2.5 text-sm'
      }`}
    >
      {children}
    </button>
  )
}

function Feature({ title, text }: { title: string; text: string }) {
  return (
    <div className="rounded-2xl border border-white/10 bg-navy-800/40 p-5 backdrop-blur">
      <h3 className="font-semibold text-mint">{title}</h3>
      <p className="mt-1.5 text-sm text-white/65">{text}</p>
    </div>
  )
}

function VoiceWave() {
  const heights = [10, 18, 28, 16, 34, 22, 40, 26, 14, 30, 20, 12]
  return (
    <div className="flex h-24 shrink-0 items-center gap-1.5 rounded-2xl border border-white/10 bg-navy-800/40 px-6">
      {heights.map((h, i) => (
        <span
          key={i}
          className="wave-bar w-1.5 rounded-full bg-gradient-to-b from-mint to-azure"
          style={{ height: h * 1.5, animationDelay: `${i * 0.09}s` }}
        />
      ))}
    </div>
  )
}

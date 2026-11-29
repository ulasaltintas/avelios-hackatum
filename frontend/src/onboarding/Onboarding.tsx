import { useState, type ReactNode } from 'react'
import Icon, { type IconName } from '../Icon'
import Logo from '../Logo'
import HeroArt from './HeroArt'
import {
  DEFAULT_PREFERENCES,
  PERSONALITIES,
  SPECIALTIES,
  type Option,
  type Preferences,
} from './options'

const STEPS = ['welcome', 'specialties', 'personality', 'done'] as const
type Step = (typeof STEPS)[number]

type Props = {
  initial?: Preferences | null
  onComplete: (prefs: Preferences) => void
  startAt?: Step // 'specialties' when the student changes their preferences: no welcome screen
  dashboard?: ReactNode // the student's history, under the welcome text
}

export default function Onboarding({ initial, onComplete, startAt = 'welcome', dashboard }: Props) {
  const [step, setStep] = useState<Step>(startAt)
  const [prefs, setPrefs] = useState<Preferences>(initial ?? DEFAULT_PREFERENCES)

  const index = STEPS.indexOf(step)
  const next = () => setStep(STEPS[Math.min(index + 1, STEPS.length - 1)])
  const back = () => setStep(STEPS[Math.max(index - 1, 0)])

  const toggle = (key: 'specialties' | 'personalities', id: string) =>
    setPrefs((p) => ({
      ...p,
      [key]: p[key].includes(id) ? p[key].filter((x) => x !== id) : [...p[key], id],
    }))

  const selectAll = (key: 'specialties' | 'personalities', options: Option[]) =>
    setPrefs((p) => ({
      ...p,
      [key]: p[key].length === options.length ? [] : options.map((o) => o.id),
    }))

  if (step === 'welcome') return <Welcome onStart={next} dashboard={dashboard} />

  const canContinue =
    (step === 'specialties' && prefs.specialties.length > 0) ||
    step === 'personality' ||
    step === 'done'

  return (
    <div className="bg-aurora min-h-screen">
      <div className="mx-auto flex min-h-screen max-w-4xl flex-col px-4 py-6 sm:px-8 sm:py-10">
        <header className="flex items-center justify-between">
          <Wordmark />
          <span className="text-sm text-white/65">
            {step === 'done' ? 'Ready' : `Step ${index} of ${STEPS.length - 2}`}
          </span>
        </header>

        <Progress value={Math.min(index, STEPS.length - 2) / (STEPS.length - 2)} />

        <main key={step} className="animate-rise flex-1 py-8 sm:py-12">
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

          {step === 'personality' && (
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

function Welcome({ onStart, dashboard }: { onStart: () => void; dashboard?: ReactNode }) {
  return (
    <div className="bg-aurora flex min-h-screen flex-col">
      <header className="mx-auto flex w-full max-w-6xl items-center justify-between px-4 py-6 sm:px-8">
        <Wordmark />
        <a href="#teacher" className="text-sm font-medium text-white/70 transition hover:text-mint">
          For teachers
        </a>
      </header>

      <main className="mx-auto flex w-full max-w-6xl flex-1 flex-col justify-center px-4 pb-10 sm:px-8">
        <div className="grid grid-cols-1 items-center gap-10 lg:grid-cols-[1.05fr_1fr] lg:gap-14">
          <div className="animate-rise">
            <span className="inline-flex items-center gap-2 rounded-full border border-mint/30 bg-mint/10 px-3 py-1 text-xs font-semibold tracking-wide text-mint uppercase">
              <span className="h-1.5 w-1.5 rounded-full bg-mint" />
              AI patient simulator for medical students
            </span>
            <h1 className="mt-5 text-5xl leading-[1.02] font-extrabold sm:text-6xl">
              Practise history taking with an <span className="text-gradient">AI patient</span>.
            </h1>
            <p className="mt-5 max-w-lg text-lg text-white/70">
              Talk by voice or text, make your diagnosis, and get instant feedback on what you missed.
            </p>

            <div className="mt-9 flex flex-wrap items-center gap-3">
              <button
                type="button"
                onClick={onStart}
                className="inline-flex items-center gap-2 rounded-full bg-mint px-8 py-4 font-semibold text-navy-950 transition hover:bg-mint-soft active:translate-y-px"
              >
                Get started
                <Icon name="arrow" className="h-5 w-5" />
              </button>
              <a
                href="#teacher"
                className="rounded-full border border-white/20 px-6 py-4 font-medium text-white/85 transition hover:border-mint/50 hover:text-mint"
              >
                Create a patient
              </a>
            </div>
          </div>

          <HeroArt className="mx-auto w-full max-w-xl drop-shadow-2xl" />
        </div>

        <ol className="mt-14 grid gap-4 sm:grid-cols-3">
          <Step n={1} icon="mic" title="Talk" text="Voice or text, like a real consultation" />
          <Step n={2} icon="search" title="Diagnose" text="The patient only tells what you ask" />
          <Step n={3} icon="clipboard" title="Get feedback" text="Key points, communication, diagnosis" />
        </ol>

        {dashboard}
      </main>

      <footer className="mx-auto w-full max-w-6xl px-4 pb-6 sm:px-8">
        <p className="text-xs text-white/45">
          A training simulation for medical education. Patients are AI-generated, may contain errors, and are not
          medical advice.
        </p>
      </footer>
    </div>
  )
}

function Step({ n, icon, title, text }: { n: number; icon: IconName; title: string; text: string }) {
  return (
    <li className="flex items-center gap-4 rounded-2xl border border-white/10 bg-navy-800/40 p-4">
      <span className="grid h-11 w-11 shrink-0 place-items-center rounded-xl bg-mint/15 text-mint">
        <Icon name={icon} className="h-5 w-5" />
      </span>
      <span>
        <span className="block font-semibold">
          <span className="mr-1.5 text-white/40">{n}</span>
          {title}
        </span>
        <span className="block text-sm text-white/60">{text}</span>
      </span>
    </li>
  )
}

function Summary({ prefs }: { prefs: Preferences }) {
  const label = (list: { id: string; label: string }[], ids: string[]) =>
    ids.map((id) => list.find((o) => o.id === id)?.label ?? id)

  const rows: [string, string[]][] = [
    ['Patients', label(SPECIALTIES, prefs.specialties)],
    ['Personalities', prefs.personalities.length ? label(PERSONALITIES, prefs.personalities) : ['Surprise me']],
  ]

  return (
    <Section title="You're all set." subtitle="Here's your practice profile. You can change it any time.">
      <div className="flex flex-col items-start gap-8 sm:flex-row sm:items-center">
        <VoiceWave />
        <dl className="w-full divide-y divide-white/10 rounded-2xl border border-white/10 bg-navy-800/50">
          {rows.map(([k, v]) => (
            <div key={k} className="flex flex-col gap-2 px-5 py-4 sm:flex-row sm:gap-6">
              <dt className="w-32 shrink-0 text-sm text-white/65">{k}</dt>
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
      <Logo className="h-9 w-9" />
      <span className="text-lg font-bold tracking-tight">Anamnesis</span>
      <span className="hidden text-sm text-white/60 sm:inline">Virtual patients for history-taking</span>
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
          ? 'border-mint bg-mint/10'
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
      <span className={`ml-2 hidden sm:inline ${selected ? 'text-navy-950/60' : 'text-white/60'}`}>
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
      className={`rounded-full bg-mint font-semibold text-navy-950 transition hover:bg-mint-soft active:translate-y-px disabled:cursor-not-allowed disabled:opacity-40 ${
        large ? 'px-8 py-4 text-base' : 'px-6 py-2.5 text-sm'
      }`}
    >
      {children}
    </button>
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

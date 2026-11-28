import { useEffect, useState } from 'react'
import Icon from '../Icon'
import Logo from '../Logo'

// Patient Constructor: the teacher describes a patient, the AI writes the case, the teacher reviews the overview
// and publishes it (or regenerates with changes). Published patients get a link that starts them directly.

type Fact = {
  id: string
  category: string
  clinical: string
  lay: string
  importance?: string
  hidden?: boolean
  added_by_ai?: boolean
  generated?: boolean
}
type Case = {
  case_id: string
  diagnosis: string
  personality?: string
  diagnosis_known?: boolean
  patient: { name: string; age: number; gender: string; occupation?: string }
  speaker?: string
  carer?: { name: string; relation: string }
  facts: Fact[]
}
type Check = { ok: boolean; text: string }
type Published = { case_id: string; name: string; age: number; gender: string; diagnosis: string; link: string }

const AREAS = [
  'presenting complaint', 'negatives', 'past medical history', 'medication', 'allergies', 'family history',
  'social history', 'ideas, concerns, expectations',
]
const PERSONALITIES = ['', 'anxious', 'chatty', 'downplayer', 'matter_of_fact', 'reserved', 'frustrated', 'sceptical']
const EXAMPLE =
  '58-year-old bus driver, crushing chest pain on the stairs at the depot since this morning, spreads into the ' +
  'left arm. Smokes 20 a day for 30 years. Father had a heart attack at 55. Takes blood-pressure tablets but ' +
  'often forgets them, and hides that he stopped his statins. Downplays everything; his wife made him come.'

async function post<T>(path: string, body: unknown): Promise<T> {
  const res = await fetch(path, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) })
  const data = await res.json().catch(() => ({}))
  if (!res.ok) throw new Error(data.error || `Server error ${res.status}`)
  return data as T
}

export default function TeacherPage() {
  const [prompt, setPrompt] = useState('')
  const [form, setForm] = useState({ name: '', age: '', gender: '', personality: '' })
  const [mode, setMode] = useState<'hidden' | 'known'>('hidden') // hidden diagnosis, or a known condition got worse
  const [draftId, setDraftId] = useState<string | null>(null)
  const [draft, setDraft] = useState<Case | null>(null)
  const [checks, setChecks] = useState<Check[]>([])
  const [changes, setChanges] = useState('')
  const [busy, setBusy] = useState<'' | 'writing' | 'publishing'>('')
  const [error, setError] = useState<string | null>(null)
  const [published, setPublished] = useState<{ case_id: string; link: string } | null>(null)
  const [library, setLibrary] = useState<Published[]>([])

  const loadLibrary = () =>
    fetch('/api/teacher/cases')
      .then((r) => r.json())
      .then((d) => setLibrary(d.cases ?? []))
      .catch(() => {})
  useEffect(() => {
    loadLibrary()
  }, [])

  async function write(revise: boolean) {
    setBusy('writing')
    setError(null)
    setPublished(null)
    try {
      const body = { prompt, ...form, diagnosis_mode: mode, ...(revise && draftId ? { draft_id: draftId, changes } : {}) }
      const r = await post<{ draft_id: string; case: Case; checks: Check[] }>('/api/teacher/draft', body)
      setDraftId(r.draft_id)
      setDraft(r.case)
      setChecks(r.checks)
      setChanges('')
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy('')
    }
  }

  async function publish() {
    if (!draftId) return
    setBusy('publishing')
    setError(null)
    try {
      setPublished(await post<{ case_id: string; link: string }>('/api/teacher/publish', { draft_id: draftId }))
      loadLibrary()
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy('')
    }
  }

  const field = 'rounded-xl border border-white/15 bg-navy-900/80 px-3 py-2 text-sm text-white placeholder:text-white/35 focus:border-mint/60 focus:outline-none'
  const p = draft?.patient

  return (
    <div className="bg-aurora min-h-screen">
      <div className="mx-auto max-w-4xl px-4 py-6 sm:px-8 sm:py-10">
        <header className="flex items-center justify-between">
          <a href="#" className="flex items-center gap-2.5">
            <Logo className="h-9 w-9" />
            <span className="text-lg font-bold tracking-tight">Anamnesis</span>
            <span className="hidden text-sm text-white/60 sm:inline">Patient Constructor</span>
          </a>
          <a href="#" className="text-sm text-white/60 hover:text-white">
            Back to practice
          </a>
        </header>

        <main className="mt-8 space-y-8">
          <section>
            <h1 className="text-2xl font-bold tracking-tight sm:text-3xl">Create a patient</h1>
            <p className="mt-2 text-white/60">
              Describe the patient in your own words. The AI writes the full history around it; you review it and
              publish. Say what the patient hides or downplays, and they will.
            </p>
            <textarea
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              rows={5}
              placeholder={EXAMPLE}
              className={`${field} mt-4 w-full resize-y text-base`}
            />
            <div className="mt-4 grid gap-2 sm:grid-cols-2">
              {([
                ['hidden', 'Hidden diagnosis', 'The patient never names it, whatever is asked. The student has to find it.'],
                ['known', 'Known condition got worse', 'The patient knows they have it (e.g. asthma, diabetes) and came because it got worse. They mention it only when asked about their medical history or medicines.'],
              ] as const).map(([id, label, hint]) => (
                <button
                  key={id}
                  type="button"
                  onClick={() => setMode(id)}
                  aria-pressed={mode === id}
                  className={`flex flex-col items-start justify-start rounded-2xl border p-3 text-left text-sm transition ${
                    mode === id ? 'border-mint/70 bg-mint/10' : 'border-white/10 bg-navy-800/40 hover:border-white/25'
                  }`}
                >
                  <span className="block font-semibold">{label}</span>
                  <span className="mt-0.5 block text-white/55">{hint}</span>
                </button>
              ))}
            </div>
            <div className="mt-3 flex flex-wrap items-center gap-2">
              <input className={`${field} w-40`} placeholder="Name (optional)" value={form.name}
                onChange={(e) => setForm({ ...form, name: e.target.value })} />
              <input className={`${field} w-24`} placeholder="Age" inputMode="numeric" value={form.age}
                onChange={(e) => setForm({ ...form, age: e.target.value.replace(/\D/g, '') })} />
              <select className={field} value={form.gender} onChange={(e) => setForm({ ...form, gender: e.target.value })}>
                <option value="">Sex: from text</option>
                <option value="female">Female</option>
                <option value="male">Male</option>
              </select>
              <select className={field} value={form.personality} onChange={(e) => setForm({ ...form, personality: e.target.value })}>
                {PERSONALITIES.map((x) => (
                  <option key={x} value={x}>{x ? `Personality: ${x.replace('_', ' ')}` : 'Personality: from text'}</option>
                ))}
              </select>
              <button
                onClick={() => (prompt.trim() ? write(false) : setPrompt(EXAMPLE))}
                disabled={!!busy}
                className="ml-auto rounded-full bg-mint px-6 py-2.5 text-sm font-semibold text-navy-950 transition hover:bg-mint-soft disabled:opacity-40"
              >
                {busy === 'writing' && !draft ? 'Writing the patient… (10–30 s)' : prompt.trim() ? 'Create patient' : 'Use the example'}
              </button>
            </div>
          </section>

          {error && <p className="rounded-xl bg-rose/15 px-4 py-2 text-sm text-rose">{error}</p>}

          {draft && p && (
            <section className="space-y-4">
              <div className="rounded-2xl border border-white/10 bg-navy-800/50 p-5">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <h2 className="text-xl font-bold">
                      {p.name} · {p.age} · {p.gender}
                    </h2>
                    <p className="text-sm text-white/60">
                      {[p.occupation, draft.personality?.replace('_', ' '),
                        draft.carer ? `${draft.carer.name} (${draft.carer.relation}) answers for them` : null]
                        .filter(Boolean).join(' · ')}
                    </p>
                  </div>
                  <span className="rounded-full bg-rose/15 px-3 py-1 text-sm text-rose">
                    {draft.diagnosis_known ? 'Known condition: ' : 'Hidden from students: '}
                    {draft.diagnosis}
                  </span>
                </div>
                <ul className="mt-4 space-y-1.5 text-sm">
                  {checks.map((c, i) => (
                    <li key={i} className={c.ok ? 'text-mint' : 'text-amber-300'}>
                      <Icon name={c.ok ? 'check' : 'alert'} className="mr-1.5 -mt-0.5 h-4 w-4" />{c.text}
                    </li>
                  ))}
                </ul>
                <p className="mt-3 text-xs text-white/60">
                  <span className="mr-3 inline-block h-2 w-2 rounded-full bg-mint" />from your description
                  <span className="mr-3 ml-4 inline-block h-2 w-2 rounded-full bg-white/40" />added by the AI
                  <Icon name="lock" className="mr-1 ml-4 -mt-0.5 h-3.5 w-3.5" />hidden until asked well
                </p>
              </div>

              {AREAS.map((area) => {
                const facts = draft.facts.filter((f) => f.category === area)
                if (!facts.length) return null
                return (
                  <div key={area} className="rounded-2xl border border-white/10 bg-navy-800/40 p-4">
                    <h3 className="mb-2 text-sm font-semibold text-white/70 capitalize">{area}</h3>
                    <ul className="space-y-2 text-sm">
                      {facts.map((f) => {
                        const mine = !f.added_by_ai && !f.generated
                        return (
                          <li key={f.id} className="flex gap-3">
                            <span className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${mine ? 'bg-mint' : 'bg-white/40'}`} />
                            <span>
                              <span className={mine ? 'text-white' : 'text-white/70'}>
                                {f.hidden && <Icon name="lock" className="mr-1 -mt-0.5 h-3.5 w-3.5 text-amber-300" label="Hidden" />}
                                {f.clinical.replace(/ \((default|added):.*\)\.?$/, '')}
                              </span>
                              {f.importance === 'key' && <span className="ml-2 text-xs text-mint">key</span>}
                              <span className="block text-white/60 italic">"{f.lay}"</span>
                            </span>
                          </li>
                        )
                      })}
                    </ul>
                  </div>
                )
              })}

              <div className="rounded-2xl border border-white/10 bg-navy-800/50 p-4">
                <div className="flex flex-wrap gap-2">
                  <input
                    className={`${field} min-w-0 flex-1`}
                    placeholder='Regenerate with changes, e.g. "make him 65, and he doesn&apos;t drink"'
                    value={changes}
                    onChange={(e) => setChanges(e.target.value)}
                  />
                  <button
                    onClick={() => write(true)}
                    disabled={!!busy || !changes.trim()}
                    className="rounded-full border border-white/20 px-5 py-2 text-sm font-medium text-white/85 transition hover:border-mint/50 hover:text-mint disabled:opacity-40"
                  >
                    {busy === 'writing' ? 'Rewriting…' : 'Regenerate'}
                  </button>
                  <button
                    onClick={publish}
                    disabled={!!busy}
                    className="rounded-full bg-mint px-6 py-2 text-sm font-semibold text-navy-950 transition hover:bg-mint-soft disabled:opacity-40"
                  >
                    {busy === 'publishing' ? 'Publishing…' : 'Approve and publish'}
                  </button>
                </div>
                {published && (
                  <p className="mt-3 text-sm text-mint">
                    Published as {published.case_id}. Students can start it here:{' '}
                    <a className="underline" href={published.link}>
                      {window.location.origin}
                      {published.link}
                    </a>{' '} · It is now part of the patient pool.
                  </p>
                )}
              </div>
            </section>
          )}

          {library.length > 0 && (
            <section>
              <h2 className="mb-3 text-lg font-semibold">Your published patients</h2>
              <ul className="divide-y divide-white/10 rounded-2xl border border-white/10 bg-navy-800/40 text-sm">
                {library.map((c) => (
                  <li key={c.case_id} className="flex flex-wrap items-center justify-between gap-2 px-4 py-3">
                    <span>
                      <span className="font-medium">{c.name}</span>
                      <span className="text-white/65"> · {c.age} · {c.gender} · {c.diagnosis} · {c.case_id}</span>
                    </span>
                    <a href={c.link} className="text-mint hover:text-mint-soft">
                      Start this patient →
                    </a>
                  </li>
                ))}
              </ul>
            </section>
          )}
        </main>
      </div>
    </div>
  )
}

import { useEffect, useState } from 'react'
import Onboarding from './onboarding/Onboarding'
import { DEFAULT_PREFERENCES, loadPreferences, savePreferences, type Preferences } from './onboarding/options'
import HistoryDashboard from './session/HistoryDashboard'
import PatientSession, { type StartFrom } from './session/PatientSession'
import ResultsView from './session/Results'
import { getSavedResult, linkedCase, type Results, type SessionInfo } from './session/api'
import { byPatient, loadHistory, type HistoryEntry } from './session/history'
import TeacherPage from './teacher/TeacherPage'

/** A past report reopened from the history, and the attempt before it (for the progress box). */
type PastReport = {
  results: Results
  session: SessionInfo
  previous: { results: Results; attempt: number } | null
  attempts: number // consultations with this patient so far
  latest: HistoryEntry // the most recent of them: "Try again" continues from it
}

export default function App() {
  // A teacher's share link (?case=ID) goes straight to that patient; #teacher opens the Patient Constructor.
  const [prefs, setPrefs] = useState<Preferences | null>(() =>
    linkedCase() ? (loadPreferences() ?? DEFAULT_PREFERENCES) : null,
  )
  const [teacher, setTeacher] = useState(() => window.location.hash === '#teacher')
  // where the setup opens: the start screen, or straight at the categories (from "Preferences")
  const [setupStart, setSetupStart] = useState<'welcome' | 'specialties'>('welcome')
  const [history, setHistory] = useState<HistoryEntry[]>(() => loadHistory())
  const [past, setPast] = useState<PastReport | null>(null)
  const [startFrom, setStartFrom] = useState<StartFrom | undefined>(undefined)
  const [notice, setNotice] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)

  useEffect(() => {
    const onHash = () => setTeacher(window.location.hash === '#teacher')
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  }, [])

  function home() {
    setHistory(loadHistory()) // a consultation may have been added
    setPast(null)
    setStartFrom(undefined)
    setSetupStart('welcome')
    setPrefs(null)
  }

  /** The attempts with this entry's patient, oldest first. */
  function attemptsOf(entry: HistoryEntry): HistoryEntry[] {
    return byPatient(loadHistory()).find((g) => g.key === entry.caseId)?.attempts ?? [entry]
  }

  async function report(entry: HistoryEntry) {
    const attempts = attemptsOf(entry)
    const i = attempts.findIndex((e) => e.sessionId === entry.sessionId)
    const before = i > 0 ? attempts[i - 1] : null
    const [now, prev] = await Promise.all([
      getSavedResult(entry.sessionId),
      before ? getSavedResult(before.sessionId).catch(() => null) : Promise.resolve(null),
    ])
    return { now, prev: prev && { results: prev.results, attempt: i }, attempts: attempts.length, latest: attempts[attempts.length - 1] }
  }

  async function open(entry: HistoryEntry) {
    setNotice(null)
    setLoading(true)
    try {
      const { now, prev, attempts, latest } = await report(entry)
      setPast({ ...now, previous: prev, attempts, latest })
    } catch (e) {
      setNotice(`Couldn't open that report: ${e instanceof Error ? e.message : String(e)}`)
    } finally {
      setLoading(false)
    }
  }

  async function treatAgain(entry: HistoryEntry, attempts: number, results?: Results) {
    setNotice(null)
    let previous = results ?? null
    if (!previous) previous = (await getSavedResult(entry.sessionId).catch(() => null))?.results ?? null
    setStartFrom({ retryOf: entry.sessionId, previous: previous && { results: previous, attempt: attempts } })
    setPast(null)
    setPrefs(loadPreferences() ?? DEFAULT_PREFERENCES)
  }

  if (teacher) return <TeacherPage />

  if (past) {
    const { latest } = past
    return (
      <ResultsView
        results={past.results}
        session={past.session}
        previous={past.previous}
        onNext={() => {
          setPast(null)
          setPrefs(loadPreferences() ?? DEFAULT_PREFERENCES)
        }}
        onRetry={() =>
          void treatAgain(latest, past.attempts, latest.sessionId === past.session.session_id ? past.results : undefined)
        }
        onEditPreferences={() => {
          setPast(null)
          setSetupStart('specialties')
        }}
        onHome={home}
      />
    )
  }

  if (!prefs) {
    return (
      <>
        <Onboarding
          key={setupStart}
          startAt={setupStart}
          initial={loadPreferences()}
          onComplete={(p) => {
            savePreferences(p)
            setPrefs(p)
          }}
          dashboard={
            <HistoryDashboard
              entries={history}
              onOpen={(e) => void open(e)}
              onRetry={(e, n) => void treatAgain(e, n)}
              onCleared={() => setHistory([])}
            />
          }
        />
        {(notice || loading) && (
          <p
            role="status"
            className="fixed inset-x-4 bottom-4 mx-auto max-w-md rounded-xl bg-navy-800 px-4 py-3 text-center text-sm shadow-lg"
          >
            {loading ? 'Opening the report…' : <span className="text-rose">{notice}</span>}
          </p>
        )}
      </>
    )
  }

  return (
    <PatientSession
      key={startFrom?.retryOf ?? 'new'}
      prefs={prefs}
      startFrom={startFrom}
      onEditPreferences={() => {
        setStartFrom(undefined)
        setSetupStart('specialties')
        setPrefs(null)
      }}
      onHome={home}
    />
  )
}

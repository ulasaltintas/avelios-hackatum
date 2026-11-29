import { useEffect, useState } from 'react'
import Onboarding from './onboarding/Onboarding'
import { DEFAULT_PREFERENCES, loadPreferences, savePreferences, type Preferences } from './onboarding/options'
import HistoryDashboard from './session/HistoryDashboard'
import PatientSession, { type StartFrom } from './session/PatientSession'
import ResultsView from './session/Results'
import { getSavedResult, linkedCase, type Results, type SessionInfo } from './session/api'
import { byPatient, isFinished, loadHistory, recordConsultation, type HistoryEntry } from './session/history'
import UnfinishedView from './session/UnfinishedView'
import TeacherPage from './teacher/TeacherPage'

type Previous = { results: Results; attempt: number; comparedTo?: number }

/** A past consultation reopened from the history: its report (or, without feedback, just the talk) and the
 * last attempt before it that has a report (for the progress box). */
type PastReport = {
  entry: HistoryEntry
  results: Results
  session: SessionInfo
  previous: Previous | null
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

  /** The last attempt with a report among these (for "Your progress"), fetched from the server. */
  async function lastReport(attempts: HistoryEntry[], attemptNumber: number): Promise<Previous | null> {
    const j = attempts.map(isFinished).lastIndexOf(true)
    if (j < 0) return null
    const saved = await getSavedResult(attempts[j].sessionId).catch(() => null)
    if (!saved || saved.results.finished === false) return null
    return { results: saved.results, attempt: attemptNumber, comparedTo: j + 1 }
  }

  async function open(entry: HistoryEntry) {
    setNotice(null)
    setLoading(true)
    try {
      const attempts = attemptsOf(entry)
      const i = attempts.findIndex((e) => e.sessionId === entry.sessionId)
      const [now, previous] = await Promise.all([getSavedResult(entry.sessionId), lastReport(attempts.slice(0, i), i)])
      setPast({ entry, ...now, previous, attempts: attempts.length, latest: attempts[attempts.length - 1] })
    } catch (e) {
      setNotice(`Couldn't open that consultation: ${e instanceof Error ? e.message : String(e)}`)
    } finally {
      setLoading(false)
    }
  }

  async function treatAgain(entry: HistoryEntry) {
    setNotice(null)
    const attempts = attemptsOf(entry)
    setStartFrom({ retryOf: entry.sessionId, previous: await lastReport(attempts, attempts.length) })
    setPast(null)
    setPrefs(loadPreferences() ?? DEFAULT_PREFERENCES)
  }

  if (teacher) return <TeacherPage />

  if (past && past.results.finished === false) {
    return (
      <UnfinishedView
        session={past.session}
        conversation={past.results.conversation ?? []}
        treatedAt={past.entry.treatedAt}
        onFeedback={(results) => {
          recordConsultation(results, past.session)
          void open(past.entry) // reopen it as a report, compared with the attempt before
        }}
        onRetry={() => void treatAgain(past.latest)}
        onHome={home}
      />
    )
  }

  if (past) {
    return (
      <ResultsView
        results={past.results}
        session={past.session}
        previous={past.previous}
        onNext={() => {
          setPast(null)
          setPrefs(loadPreferences() ?? DEFAULT_PREFERENCES)
        }}
        onRetry={() => void treatAgain(past.latest)}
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
              onRetry={(e) => void treatAgain(e)}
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

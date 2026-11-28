import { useEffect, useState } from 'react'
import Onboarding from './onboarding/Onboarding'
import { DEFAULT_PREFERENCES, loadPreferences, savePreferences, type Preferences } from './onboarding/options'
import PatientSession from './session/PatientSession'
import { linkedCase } from './session/api'
import TeacherPage from './teacher/TeacherPage'

export default function App() {
  // A teacher's share link (?case=ID) goes straight to that patient; #teacher opens the Patient Constructor.
  const [prefs, setPrefs] = useState<Preferences | null>(() =>
    linkedCase() ? (loadPreferences() ?? DEFAULT_PREFERENCES) : null,
  )
  const [teacher, setTeacher] = useState(() => window.location.hash === '#teacher')
  // where the setup opens: the start screen, or straight at the categories (from "Preferences")
  const [setupStart, setSetupStart] = useState<'welcome' | 'specialties'>('welcome')

  useEffect(() => {
    const onHash = () => setTeacher(window.location.hash === '#teacher')
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  }, [])

  if (teacher) return <TeacherPage />

  if (!prefs) {
    return (
      <Onboarding
        key={setupStart}
        startAt={setupStart}
        initial={loadPreferences()}
        onComplete={(p) => {
          savePreferences(p)
          setPrefs(p)
        }}
      />
    )
  }

  return (
    <PatientSession
      prefs={prefs}
      onEditPreferences={() => {
        setSetupStart('specialties')
        setPrefs(null)
      }}
      onHome={() => {
        setSetupStart('welcome')
        setPrefs(null)
      }}
    />
  )
}

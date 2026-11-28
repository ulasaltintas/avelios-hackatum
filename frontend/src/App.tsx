import { useState } from 'react'
import Onboarding from './onboarding/Onboarding'
import { loadPreferences, savePreferences, type Preferences } from './onboarding/options'
import PatientSession from './session/PatientSession'

export default function App() {
  const [prefs, setPrefs] = useState<Preferences | null>(null)

  if (!prefs) {
    return (
      <Onboarding
        initial={loadPreferences()}
        onComplete={(p) => {
          savePreferences(p)
          setPrefs(p)
        }}
      />
    )
  }

  return <PatientSession prefs={prefs} onEditPreferences={() => setPrefs(null)} />
}

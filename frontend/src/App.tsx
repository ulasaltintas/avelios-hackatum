import { useState } from 'react'
import Onboarding from './onboarding/Onboarding'
import { loadPreferences, savePreferences, type Preferences } from './onboarding/options'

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

  // Placeholder until the patient session screen exists.
  return (
    <div className="bg-aurora grid min-h-screen place-items-center px-4 text-center">
      <div>
        <h1 className="text-3xl font-bold">Patient session coming soon</h1>
        <pre className="mx-auto mt-6 max-w-md overflow-auto rounded-xl bg-navy-900/80 p-4 text-left text-xs text-mint-soft">
          {JSON.stringify(prefs, null, 2)}
        </pre>
        <button onClick={() => setPrefs(null)} className="mt-6 text-sm text-mint hover:underline">
          Edit preferences
        </button>
      </div>
    </div>
  )
}

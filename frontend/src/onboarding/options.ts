// Preference options shown during onboarding.
// The `id`s are stable keys: the patient engine will later use them
// to pick which subset of cases / personas to serve the student.

export type Option = {
  id: string
  label: string
  hint: string
}

export type Preferences = {
  specialties: string[]
  personalities: string[]
}

// Hints are written as the patient would say it — lay language, not diagnoses.
export const SPECIALTIES: Option[] = [
  { id: 'cardiology', label: 'Cardiology', hint: '"My chest feels tight on the stairs."' },
  { id: 'respiratory', label: 'Respiratory', hint: '"I just can\'t catch my breath."' },
  { id: 'gastro', label: 'Gastroenterology', hint: '"My stomach has been off for weeks."' },
  { id: 'neurology', label: 'Neurology', hint: '"These headaches are new."' },
  { id: 'psychiatry', label: 'Mental health', hint: '"I haven\'t been sleeping much."' },
  { id: 'msk', label: 'Musculoskeletal', hint: '"My back went when I lifted a box."' },
  { id: 'teacher', label: "Teacher's patients", hint: 'Patients your teacher created' },
  { id: 'paediatrics', label: 'Paediatrics', hint: 'Talk to a worried parent' },
  { id: 'geriatrics', label: 'Geriatrics', hint: '"I keep forgetting my tablets."' },
]

export const PERSONALITIES: Option[] = [
  { id: 'anxious', label: 'Anxious', hint: 'Worries about everything' },
  { id: 'downplaying', label: 'Downplays it', hint: '"It\'s probably nothing."' },
  { id: 'chatty', label: 'Chatty', hint: 'Goes off on tangents' },
  { id: 'reserved', label: 'Reserved', hint: 'Short answers, needs coaxing' },
  { id: 'frustrated', label: 'Frustrated', hint: 'Has been waiting for hours' },
  { id: 'sceptical', label: 'Sceptical', hint: '"I read online that…"' },
]

export const DEFAULT_PREFERENCES: Preferences = {
  specialties: [],
  personalities: [],
}

const STORAGE_KEY = 'vip.preferences'

export function loadPreferences(): Preferences | null {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (!raw) return null
    // Only the choices onboarding still asks for: an old saved "difficulty" must not reach the server
    // (it always uses the realistic patient now).
    const saved = JSON.parse(raw)
    return {
      specialties: Array.isArray(saved.specialties) ? saved.specialties : DEFAULT_PREFERENCES.specialties,
      personalities: Array.isArray(saved.personalities) ? saved.personalities : DEFAULT_PREFERENCES.personalities,
    }
  } catch {
    return null
  }
}

export function savePreferences(prefs: Preferences) {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(prefs))
  } catch {
    // storage unavailable (private mode etc.) — preferences stay in memory
  }
}

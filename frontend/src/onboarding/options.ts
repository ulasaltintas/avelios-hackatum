// Preference options shown during onboarding.
// The `id`s are stable keys: the patient engine will later use them
// to pick which subset of cases / personas to serve the student.

export type Option = {
  id: string
  label: string
  hint: string
}

export type StudyStage = 'preclinical' | 'clinical' | 'final-year' | 'resident'
export type Difficulty = 'gentle' | 'realistic' | 'challenging'

export type Preferences = {
  stage: StudyStage | null
  specialties: string[]
  skills: string[]
  personalities: string[]
  difficulty: Difficulty
}

export const STUDY_STAGES: { id: StudyStage; label: string; hint: string }[] = [
  { id: 'preclinical', label: 'Pre-clinical', hint: 'Years 1–2, first patient contact' },
  { id: 'clinical', label: 'Clinical years', hint: 'Rotations and clerkships' },
  { id: 'final-year', label: 'Final year / PJ', hint: 'Getting exam-ready' },
  { id: 'resident', label: 'Resident', hint: 'Sharpening communication' },
]

// Hints are written as the patient would say it — lay language, not diagnoses.
export const SPECIALTIES: Option[] = [
  { id: 'cardiology', label: 'Cardiology', hint: '"My chest feels tight on the stairs."' },
  { id: 'respiratory', label: 'Respiratory', hint: '"I just can\'t catch my breath."' },
  { id: 'gastro', label: 'Gastroenterology', hint: '"My stomach has been off for weeks."' },
  { id: 'neurology', label: 'Neurology', hint: '"These headaches are new."' },
  { id: 'psychiatry', label: 'Mental health', hint: '"I haven\'t been sleeping much."' },
  { id: 'endocrine', label: 'Endocrine & metabolic', hint: '"I\'m thirsty all the time."' },
  { id: 'infectious', label: 'Infectious disease', hint: '"I came back from holiday with a fever."' },
  { id: 'msk', label: 'Musculoskeletal', hint: '"My back went when I lifted a box."' },
  { id: 'paediatrics', label: 'Paediatrics', hint: 'Talk to a worried parent' },
  { id: 'geriatrics', label: 'Geriatrics', hint: '"I keep forgetting my tablets."' },
  { id: 'womens-health', label: "Women's health", hint: '"My periods have changed."' },
  { id: 'emergency', label: 'Emergency', hint: 'Acute, time-pressured cases' },
]

export const SKILLS: Option[] = [
  { id: 'history-taking', label: 'History taking', hint: 'Uncover the full story' },
  { id: 'bad-news', label: 'Breaking bad news', hint: 'Deliver difficult results' },
  { id: 'medication-review', label: 'Medication review', hint: 'Adherence and side effects' },
  { id: 'lifestyle', label: 'Lifestyle counselling', hint: 'Smoking, alcohol, diet' },
  { id: 'shared-decision', label: 'Shared decision-making', hint: 'Weigh options together' },
  { id: 'de-escalation', label: 'Handling upset patients', hint: 'Stay calm under pressure' },
]

export const PERSONALITIES: Option[] = [
  { id: 'anxious', label: 'Anxious', hint: 'Worries about everything' },
  { id: 'downplaying', label: 'Downplays it', hint: '"It\'s probably nothing."' },
  { id: 'chatty', label: 'Chatty', hint: 'Goes off on tangents' },
  { id: 'reserved', label: 'Reserved', hint: 'Short answers, needs coaxing' },
  { id: 'frustrated', label: 'Frustrated', hint: 'Has been waiting for hours' },
  { id: 'sceptical', label: 'Sceptical', hint: '"I read online that…"' },
]

export const DIFFICULTIES: { id: Difficulty; label: string; hint: string }[] = [
  { id: 'gentle', label: 'Gentle', hint: 'Patient is open and forthcoming' },
  { id: 'realistic', label: 'Realistic', hint: 'Facts come out when you ask well' },
  { id: 'challenging', label: 'Challenging', hint: 'Vague, emotional, holds things back' },
]

export const DEFAULT_PREFERENCES: Preferences = {
  stage: null,
  specialties: [],
  skills: [],
  personalities: [],
  difficulty: 'realistic',
}

const STORAGE_KEY = 'vip.preferences'

export function loadPreferences(): Preferences | null {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    return raw ? { ...DEFAULT_PREFERENCES, ...JSON.parse(raw) } : null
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

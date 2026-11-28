import type { Preferences } from '../onboarding/options'

export type SessionInfo = {
  session_id: string
  patient: { name: string | null; age: string | number | null; gender: string | null }
  speaker: string
  persona: string
  note: string | null
}

export async function createSession(prefs: Preferences): Promise<SessionInfo> {
  const res = await fetch('/api/session', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    // Testing: open the app with ?case=RES0017 to always get that case.
    body: JSON.stringify({ ...prefs, case_id: new URLSearchParams(location.search).get('case') }),
  })
  if (!res.ok) throw new Error(`Could not start a patient (${res.status})`)
  return res.json()
}

/** Sends the doctor's message and calls onToken for each streamed piece of the reply. */
export async function sendMessage(sessionId: string, message: string, onToken: (piece: string) => void) {
  const res = await fetch('/api/chat', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ session_id: sessionId, message }),
  })
  if (!res.ok || !res.body) throw new Error(`Patient did not answer (${res.status})`)
  const reader = res.body.getReader()
  const decoder = new TextDecoder()
  for (;;) {
    const { done, value } = await reader.read()
    if (done) break
    onToken(decoder.decode(value, { stream: true }))
  }
}

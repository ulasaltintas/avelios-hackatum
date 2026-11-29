import type { Preferences } from '../onboarding/options'

// The Python server (python run.py, vip/server.py). The Vite dev server proxies /api to it.

export type Status = { mode: 'mock' | 'openai'; voice: 'browser' | 'openai' | 'elevenlabs' }

export type SessionInfo = {
  session_id: string
  case_id?: string // older servers don't send it
  patient: { name: string; age: number; age_text: string | null; gender: string; occupation: string }
  speaker: string
  persona: { persona_id: string; label: string }
  specialty: string
  real: boolean
  difficulty: string
  note: string | null
}

/** What the patient said in one turn. `ending` means the consultation is over. */
export type TurnResult = { reply: string; emotion: string; ending: boolean; transcript: string }

/** One spoken piece of the reply (its first sentence, then the rest), in order. */
export type AudioPiece = { text: string; emotion: string; src: string }

export type Fact = { clinical: string; key?: boolean; evidence?: string; missing?: string }
/** A few related key facts under one label; covered = all of them came out, partial = some. */
export type FactStatus = 'covered' | 'partial' | 'not_covered'
export type KeyPoint = {
  label: string
  status: FactStatus
  found?: number // how many of its facts came out (older results: missing)
  total?: number
  facts?: { clinical: string; status: FactStatus; evidence: string }[]
  evidence: string[]
  missing: string[]
}
export type Results = {
  coverage: {
    percent: number | null
    key_percent: number | null
    missed_key: string[]
    partial_key?: Fact[]
    categories: { category: string; found: Fact[]; partial?: Fact[]; missed: Fact[] }[]
    key_points?: KeyPoint[] // the key facts summarised into a few points (feedback/coverage.py)
  }
  coverage_method: 'live' | 'evidence'
  diagnosis: string | null
  turns: number
  feedback: null | {
    strengths: string[]
    improvements: string[]
    try_saying?: string[] // one example sentence per improvement ("" if none); older results have none
  }
  conversation?: { role: 'doctor' | 'patient'; text: string; at?: number }[] // for the transcript download
  communication?: Communication | null // feedback/checklist.py; older results have another shape
  diagnosis_check?: DiagnosisCheck | null // did the student tell the patient the right diagnosis
  too_short?: boolean // fewer than 3 questions: no feedback is given
  hints_used?: number
  finished?: boolean // false: a saved consultation that never got feedback (vip/server.py _save_draft)
  feedback_note: string | null
}

/** One Calgary-Cambridge point: "yes", "no", or "n_a" (the situation never came up). */
/** What the student told the patient is wrong, judged against the case diagnosis (feedback/diagnosis.py). */
export type DiagnosisCheck = {
  verdict: 'correct' | 'partly' | 'incorrect' | 'not_stated'
  stated: string
  evidence_turns: number[]
  explanation: string
}
export type Rating = 'yes' | 'no' | 'n_a'
export type CheckItem = {
  id: string
  label: string
  group: string
  rule: 'once' | 'throughout'
  rating: Rating
  evidence_turns: number[]
  comment: string
}
export type Count = { yes: number; applicable: number }
/** The 12-point communication checklist (feedback/checklist.py): yes answers per section and in total. */
export type Communication = {
  checklist: CheckItem[]
  sections: Record<string, Count>
  total: Count
  group_labels: Record<string, string>
  jargon_used: string[]
  fixed?: boolean
}

async function post<T>(path: string, body: unknown): Promise<T> {
  const res = await fetch(path, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(body),
  })
  const data = await res.json().catch(() => ({}))
  if (!res.ok) throw new Error(data.error || `Server error ${res.status}`)
  return data as T
}

export async function getStatus(): Promise<Status> {
  const res = await fetch('/api/status')
  if (!res.ok) throw new Error(`Server error ${res.status}`)
  return res.json()
}

/** A patient from a real recorded interview, or (generate) a brand-new one written for you in 10-30 s. */
// A teacher's share link (?case=ID): the first patient of this visit is that case, then normal practice.
let pendingCase: string | null = new URLSearchParams(window.location.search).get('case')

export function linkedCase(): string | null {
  return pendingCase
}

export function createSession(prefs: Preferences, generate = false, retryOf?: string): Promise<SessionInfo> {
  if (retryOf) return post('/api/session', { retry_of: retryOf }) // "Try again": the same patient once more
  if (pendingCase && !generate) {
    const case_id = pendingCase
    pendingCase = null
    window.history.replaceState(null, '', window.location.pathname) // "New patient" is a normal one again
    return post('/api/session', { ...prefs, case_id, personalities: undefined })
  }
  return post('/api/session', generate ? { ...prefs, source: 'generate' } : prefs)
}

/** One slow step of the report (fact check, written feedback, communication checklist). */
export type ReportStep = { id: string; label: string }
/** Which steps the server will run and which have finished. They may finish in any order. */
export type ReportProgress = { steps: ReportStep[]; done: string[] }

/**
 * End the consultation and get the results. The server streams one event as each step finishes
 * (vip/server.py end_stream), so onProgress can show real progress during the 15-30 s of LLM calls.
 */
export type Hint = {
  hint?: string
  used: number
  left: number
  limit_reached?: boolean
  message?: string
}

/** A nudge for a stuck student (at most 3 per consultation), or the warning once they are used up. */
export function getHint(sessionId: string): Promise<Hint> {
  return post('/api/hint', { session_id: sessionId })
}

export async function endSession(sessionId: string, onProgress?: (p: ReportProgress) => void): Promise<Results> {
  const res = await fetch('/api/end', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ session_id: sessionId, stream: true }),
  })
  if (!res.ok || !res.body) {
    const data = await res.json().catch(() => ({}))
    throw new Error(data.error || `Server error ${res.status}`)
  }
  let steps: ReportStep[] = []
  const done: string[] = []
  let results: Results | null = null
  for await (const ev of readEvents(res.body)) {
    if (ev.type === 'steps') {
      steps = ev.steps
      onProgress?.({ steps, done: [...done] })
    } else if (ev.type === 'step_done') {
      done.push(ev.step)
      onProgress?.({ steps, done: [...done] })
    } else if (ev.type === 'done') {
      const { type: _type, ...rest } = ev // eslint-disable-line @typescript-eslint/no-unused-vars
      results = rest as Results
    } else if (ev.type === 'error') throw new Error(ev.error)
  }
  if (!results) throw new Error('The connection ended before the report was ready.')
  return results
}

/** A finished report saved on the server, reopened from the history (vip/server.py saved_result). */
export async function getSavedResult(sessionId: string): Promise<{ results: Results; session: SessionInfo }> {
  const res = await fetch(`/api/results/${encodeURIComponent(sessionId)}`)
  const data = await res.json().catch(() => ({}))
  if (!res.ok) throw new Error(data.error || `Server error ${res.status}`)
  const { session, ...results } = data
  return { results: results as Results, session: session as SessionInfo }
}

type TurnInput = { text?: string; audio_b64?: string; audio_name?: string; interrupted_heard?: string }

/**
 * One turn. Text mode: onText gets the reply as it is written. Voice mode: onAudio gets each spoken piece.
 * onTranscript gets what the server heard (useful when the student spoke).
 */
export async function sendTurn(
  sessionId: string,
  input: TurnInput,
  voiced: boolean,
  handlers: {
    onTranscript?: (text: string) => void
    onText?: (soFar: string) => void
    onAudio?: (piece: AudioPiece) => void
  },
): Promise<TurnResult> {
  const res = await fetch('/api/turn', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ session_id: sessionId, stream: true, speak: voiced, text_stream: !voiced, ...input }),
  })
  if (!res.ok || !res.body) {
    const data = await res.json().catch(() => ({}))
    throw new Error(data.error || `Patient did not answer (${res.status})`)
  }
  let done: TurnResult | null = null
  for await (const ev of readEvents(res.body)) {
    if (ev.type === 'transcript') handlers.onTranscript?.(ev.text)
    else if (ev.type === 'text') handlers.onText?.(ev.text)
    else if (ev.type === 'audio')
      handlers.onAudio?.({ text: ev.text, emotion: ev.emotion, src: `data:${ev.mime};base64,${ev.audio_b64}` })
    else if (ev.type === 'done') done = ev
    else if (ev.type === 'error') throw new Error(ev.error)
  }
  if (!done) throw new Error('The connection ended before the patient finished.')
  return done
}

// Newline-delimited JSON events.
// eslint-disable-next-line @typescript-eslint/no-explicit-any -- events are checked by their type field
async function* readEvents(body: ReadableStream<Uint8Array>): AsyncGenerator<any> {
  const reader = body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  try {
    for (;;) {
      const { value, done } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      let i
      while ((i = buffer.indexOf('\n')) >= 0) {
        const line = buffer.slice(0, i).trim()
        buffer = buffer.slice(i + 1)
        if (line) yield JSON.parse(line)
      }
    }
    buffer += decoder.decode()
    if (buffer.trim()) yield JSON.parse(buffer)
  } finally {
    reader.cancel().catch(() => {})
  }
}

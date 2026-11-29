import type { Results, SessionInfo } from './api'

// The student's own practice history: one entry per finished consultation, kept in this browser
// (there are no accounts). The full report stays on the server (logs/results) and is fetched again by
// its session id, which only this browser knows. Storage may be blocked (private window): then the
// history is simply empty and nothing breaks.

export type Verdict = 'correct' | 'partly' | 'incorrect' | 'not_stated'

export type HistoryEntry = {
  sessionId: string
  caseId: string
  treatedAt: string // ISO date and time of the first answered question
  finished?: boolean // false: the student left before asking for feedback (older entries: finished)
  patient: { name: string; age: number; ageText: string | null; gender: string }
  specialty: string
  persona: string
  turns: number
  hintsUsed: number
  tooShort: boolean
  keyFound: number | null // partly found counts half
  keyTotal: number | null
  commYes: number | null
  commTotal: number | null
  verdict: Verdict | null
}

/** One patient and every time the student treated them, oldest first. */
export type PatientHistory = { key: string; latest: HistoryEntry; attempts: HistoryEntry[] }

const STORAGE_KEY = 'vip.history'
const MAX_ENTRIES = 200

export function loadHistory(): HistoryEntry[] {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    const list = raw ? JSON.parse(raw) : []
    return Array.isArray(list) ? list.filter(isEntry) : []
  } catch {
    return []
  }
}

function save(list: HistoryEntry[]) {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(list.slice(-MAX_ENTRIES)))
  } catch {
    // storage blocked or full: this consultation just isn't remembered
  }
}

function isEntry(x: unknown): x is HistoryEntry {
  const e = x as HistoryEntry
  return !!e && typeof e.sessionId === 'string' && typeof e.treatedAt === 'string' && !!e.patient?.name
}

/** Remember a finished consultation, keeping the date it started. Ending twice replaces its entry. */
export function recordConsultation(results: Results, session: SessionInfo, now = new Date()): HistoryEntry {
  const list = loadHistory()
  const started = list.find((e) => e.sessionId === session.session_id)?.treatedAt
  const entry = { ...summarize(results, session, now), ...(started ? { treatedAt: started } : {}) }
  save([...list.filter((e) => e.sessionId !== entry.sessionId), entry])
  return entry
}

/** Remember a consultation that is still going (after every answered question), so it is kept even if
 * the student never asks for feedback. A finished entry is never turned back into an unfinished one. */
export function recordUnfinished(session: SessionInfo, turns: number, hintsUsed: number, now = new Date()) {
  const list = loadHistory()
  const old = list.find((e) => e.sessionId === session.session_id)
  if (old && old.finished !== false) return
  const p = session.patient
  const entry: HistoryEntry = {
    sessionId: session.session_id,
    caseId: session.case_id ?? `${p.name}|${p.age}`,
    treatedAt: old?.treatedAt ?? now.toISOString(),
    finished: false,
    patient: { name: p.name, age: p.age, ageText: p.age_text, gender: p.gender },
    specialty: session.specialty,
    persona: session.persona.label,
    turns,
    hintsUsed,
    tooShort: false,
    keyFound: null,
    keyTotal: null,
    commYes: null,
    commTotal: null,
    verdict: null,
  }
  save([...list.filter((e) => e.sessionId !== entry.sessionId), entry])
}

export const isFinished = (e: HistoryEntry) => e.finished !== false

export function forgetConsultation(sessionId: string) {
  save(loadHistory().filter((e) => e.sessionId !== sessionId))
}

export function clearHistory() {
  try {
    localStorage.removeItem(STORAGE_KEY)
  } catch {
    // nothing to clear
  }
}

export function summarize(r: Results, s: SessionInfo, now = new Date()): HistoryEntry {
  const points = r.coverage.key_points ?? []
  const comm = r.communication?.total ? r.communication.total : null
  const p = s.patient
  return {
    sessionId: s.session_id,
    caseId: s.case_id ?? `${p.name}|${p.age}`,
    treatedAt: now.toISOString(),
    finished: true,
    patient: { name: p.name, age: p.age, ageText: p.age_text, gender: p.gender },
    specialty: s.specialty,
    persona: s.persona.label,
    turns: r.turns,
    hintsUsed: r.hints_used ?? 0,
    tooShort: r.too_short === true,
    keyFound: points.length ? keyScore(points) : null,
    keyTotal: points.length || null,
    commYes: comm ? comm.yes : null,
    commTotal: comm ? comm.applicable : null,
    verdict: r.diagnosis_check?.verdict ?? null,
  }
}

export function keyScore(points: { status: string }[]): number {
  return points.reduce((sum, k) => sum + (k.status === 'covered' ? 1 : k.status === 'partial' ? 0.5 : 0), 0)
}

/** Entries grouped by patient, the most recently treated patient first. */
export function byPatient(list: HistoryEntry[]): PatientHistory[] {
  const groups = new Map<string, HistoryEntry[]>()
  for (const e of [...list].sort((a, b) => a.treatedAt.localeCompare(b.treatedAt))) {
    groups.set(e.caseId, [...(groups.get(e.caseId) ?? []), e])
  }
  return [...groups.entries()]
    .map(([key, attempts]) => ({ key, attempts, latest: attempts[attempts.length - 1] }))
    .sort((a, b) => b.latest.treatedAt.localeCompare(a.latest.treatedAt))
}

/** Key-point share 0..1 of a scored consultation, or null. */
export function keyShare(e: HistoryEntry): number | null {
  return isFinished(e) && !e.tooShort && e.keyTotal ? (e.keyFound ?? 0) / e.keyTotal : null
}

export function formatDate(iso: string, withTime = true): string {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleString(undefined, {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    ...(withTime ? { hour: '2-digit', minute: '2-digit' } : {}),
  })
}

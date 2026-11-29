// Run: node --experimental-strip-types src/session/__tests__/history.test.ts  (no test framework needed)
import assert from 'node:assert/strict'
import { test } from 'node:test'

const store = new Map<string, string>()
let blocked = false
;(globalThis as any).localStorage = {
  getItem: (k: string) => { if (blocked) throw new Error('blocked'); return store.get(k) ?? null },
  setItem: (k: string, v: string) => { if (blocked) throw new Error('blocked'); store.set(k, v) },
  removeItem: (k: string) => { store.delete(k) },
}

const h = await import('../history.ts')

const session = (id: string, caseId: string, name = 'Marcus Hale') => ({
  session_id: id, case_id: caseId,
  patient: { name, age: 58, age_text: null, gender: 'male', occupation: 'bus driver' },
  speaker: 'patient', persona: { persona_id: 'anxious', label: 'Anxious' }, specialty: 'Cardiology',
  real: true, difficulty: 'realistic', note: null,
}) as any
const results = (statuses: string[], extra: object = {}) => ({
  coverage: { percent: 50, key_percent: 50, missed_key: [], categories: [],
    key_points: statuses.map((status, i) => ({ label: `k${i}`, status, evidence: [], missing: [] })) },
  coverage_method: 'evidence', diagnosis: 'angina', turns: 12, feedback: null, feedback_note: null,
  communication: { checklist: [], sections: {}, total: { yes: 7, applicable: 10 }, group_labels: {}, jargon_used: [] },
  diagnosis_check: { verdict: 'partly', stated: 'heart', evidence_turns: [], explanation: '' },
  hints_used: 2, ...extra,
}) as any

test('records the date, scores and groups attempts per patient', () => {
  store.clear()
  h.recordConsultation(results(['covered', 'partial', 'not_covered']), session('a1', 'case1'), new Date('2026-11-27T10:00:00Z'))
  h.recordConsultation(results(['covered', 'covered', 'partial']), session('a2', 'case1'), new Date('2026-11-28T15:30:00Z'))
  h.recordConsultation(results([]), session('b1', 'case2', 'Jane Doe'), new Date('2026-11-28T09:00:00Z'))
  const list = h.loadHistory()
  assert.equal(list.length, 3)
  const first = list.find((e) => e.sessionId === 'a1')!
  assert.equal(first.treatedAt, '2026-11-27T10:00:00.000Z')
  assert.equal(first.keyFound, 1.5) // partly found counts half
  assert.equal(first.keyTotal, 3)
  assert.deepEqual([first.commYes, first.commTotal, first.verdict, first.hintsUsed], [7, 10, 'partly', 2])
  assert.equal(list.find((e) => e.sessionId === 'b1')!.keyTotal, null) // no key points: not scored

  const groups = h.byPatient(list)
  assert.deepEqual(groups.map((g) => g.key), ['case1', 'case2']) // most recently treated first
  assert.deepEqual(groups[0].attempts.map((e) => e.sessionId), ['a1', 'a2']) // oldest attempt first
  assert.equal(groups[0].latest.sessionId, 'a2')
  assert.equal(h.keyShare(groups[0].latest), 2.5 / 3)
})

test('ending the same session twice keeps one entry; too-short talks are not scored', () => {
  store.clear()
  h.recordConsultation(results(['covered']), session('a1', 'case1'))
  h.recordConsultation(results(['covered'], { too_short: true }), session('a1', 'case1'))
  const list = h.loadHistory()
  assert.equal(list.length, 1)
  assert.equal(list[0].tooShort, true)
  assert.equal(h.keyShare(list[0]), null)
})

test('forget, clear, corrupt data and blocked storage do not break anything', () => {
  store.clear()
  h.recordConsultation(results(['covered']), session('a1', 'case1'))
  h.recordConsultation(results(['covered']), session('a2', 'case1'))
  h.forgetConsultation('a1')
  assert.deepEqual(h.loadHistory().map((e) => e.sessionId), ['a2'])
  h.clearHistory()
  assert.deepEqual(h.loadHistory(), [])
  store.set('vip.history', '{not json')
  assert.deepEqual(h.loadHistory(), [])
  store.set('vip.history', JSON.stringify([{ junk: true }, null]))
  assert.deepEqual(h.loadHistory(), [])
  blocked = true
  assert.doesNotThrow(() => h.recordConsultation(results(['covered']), session('a3', 'case1')))
  assert.deepEqual(h.loadHistory(), [])
  blocked = false
})

test('keeps at most 200 consultations, dropping the oldest', () => {
  store.clear()
  for (let i = 0; i < 205; i++) h.recordConsultation(results(['covered']), session(`s${i}`, 'case1'), new Date(Date.UTC(2026, 0, 1, 0, i)))
  const list = h.loadHistory()
  assert.equal(list.length, 200)
  assert.equal(list[0].sessionId, 's5')
})

test('older servers without case_id still group by patient', () => {
  store.clear()
  const s = session('x1', 'ignored'); delete s.case_id
  assert.equal(h.recordConsultation(results([]), s).caseId, 'Marcus Hale|58')
})

test('a consultation is kept after every answer, even without feedback', () => {
  store.clear()
  const s = session('u1', 'case1')
  h.recordUnfinished(s, 1, 0, new Date('2026-11-29T08:00:00Z'))
  h.recordUnfinished(s, 4, 1, new Date('2026-11-29T08:05:00Z'))
  let [e] = h.loadHistory()
  assert.equal(h.loadHistory().length, 1)
  assert.deepEqual([e.finished, e.turns, e.hintsUsed], [false, 4, 1])
  assert.equal(e.treatedAt, '2026-11-29T08:00:00.000Z') // the date it started
  assert.equal(h.isFinished(e), false)
  assert.equal(h.keyShare(e), null) // not scored, not in the trend

  // feedback later: the same entry becomes a report, keeping the start date
  h.recordConsultation(results(['covered', 'covered']), s, new Date('2026-11-29T08:20:00Z'))
  ;[e] = h.loadHistory()
  assert.deepEqual([h.loadHistory().length, e.finished, e.keyFound, e.treatedAt], [1, true, 2, '2026-11-29T08:00:00.000Z'])

  // a late turn event never turns a report back into an unfinished talk
  h.recordUnfinished(s, 5, 1)
  assert.equal(h.loadHistory()[0].finished, true)
})

test('older entries without the finished flag count as finished', () => {
  store.clear()
  const old = { ...h.summarize(results(['covered']), session('o1', 'case1')) } as any
  delete old.finished
  store.set('vip.history', JSON.stringify([old]))
  assert.equal(h.isFinished(h.loadHistory()[0]), true)
})

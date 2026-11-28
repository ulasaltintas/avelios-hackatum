import type { Results, SessionInfo } from './api'

// The "Download transcript" PDF: who the patient was, the consultation, the final diagnosis, then the
// full conversation with times. jsPDF is loaded only when the button is clicked, so the app stays small.

const PAGE = { w: 595.28, h: 841.89, margin: 50 } // A4 in points
const INK: [number, number, number] = [20, 24, 43]
const MUTED: [number, number, number] = [107, 114, 128]
const TEAL: [number, number, number] = [13, 148, 136]
const PANEL: [number, number, number] = [243, 245, 249]

/** jsPDF's built-in fonts only know Western characters: use plain quotes and dashes, drop the rest. */
function plain(text: string): string {
  return text
    .replace(/[‘’]/g, "'")
    .replace(/[“”]/g, '"')
    .replace(/[–—]/g, '-')
    .replace(/…/g, '...')
    .replace(/[^\x20-\xFF\n]/g, '')
}

function capitalise(text: string) {
  return text.charAt(0).toUpperCase() + text.slice(1)
}

function clock(seconds?: number) {
  if (seconds === undefined) return ''
  return `${String(Math.floor(seconds / 60)).padStart(2, '0')}:${String(Math.floor(seconds % 60)).padStart(2, '0')}`
}

export async function downloadTranscriptPdf(r: Results, session: SessionInfo): Promise<void> {
  const { jsPDF } = await import('jspdf')
  const doc = new jsPDF({ unit: 'pt', format: 'a4' })
  const p = session.patient
  const conversation = r.conversation ?? []
  const width = PAGE.w - 2 * PAGE.margin
  const now = new Date()
  const date = now.toLocaleDateString('en-GB', { day: 'numeric', month: 'long', year: 'numeric' })
  const age = p.age_text ?? `${p.age} years`
  const last = conversation.at(-1)?.at
  let y = PAGE.margin

  const text = (value: string, x: number, size: number, style: 'normal' | 'bold' | 'italic', color = INK) => {
    doc.setFont('helvetica', style)
    doc.setFontSize(size)
    doc.setTextColor(...color)
    doc.text(plain(value), x, y)
  }

  /** A shaded panel with a small heading and label / value rows. */
  const panel = (title: string, rows: [string, string][]) => {
    const rowH = 16
    const height = 30 + rows.length * rowH
    doc.setFillColor(...PANEL)
    doc.roundedRect(PAGE.margin, y, width, height, 6, 6, 'F')
    y += 20
    text(title.toUpperCase(), PAGE.margin + 14, 8.5, 'bold', TEAL)
    for (const [label, value] of rows) {
      y += rowH
      text(label, PAGE.margin + 14, 10, 'normal', MUTED)
      text(value, PAGE.margin + 120, 10, 'bold')
    }
    y += 24
  }

  // ---- header
  text('CONSULTATION TRANSCRIPT', PAGE.margin, 9, 'bold', TEAL)
  y += 24
  text(`${p.name}, ${age}`, PAGE.margin, 20, 'bold')
  y += 16
  text(`VIP - Virtual Interview Patient  ·  ${date}`, PAGE.margin, 9.5, 'normal', MUTED)
  y += 22

  // ---- patient and consultation
  const patientRows: [string, string][] = [
    ['Patient', p.name],
    ['Age', age],
    ['Sex', capitalise(p.gender || '-')],
  ]
  if (p.occupation) patientRows.push(['Occupation', capitalise(p.occupation)])
  patientRows.push(['Personality', session.persona.label])
  if (session.speaker && session.speaker.toLowerCase() !== 'patient') patientRows.push(['Answered by', capitalise(session.speaker)])
  panel('Patient', patientRows)

  const consultationRows: [string, string][] = [
    ['Date', date],
    ['Questions asked', String(r.turns)],
  ]
  if (last !== undefined) consultationRows.push(['Length', `${clock(last)} min`])
  panel('Consultation', consultationRows)

  // ---- final diagnosis (highlighted)
  const diagnosis = doc.splitTextToSize(plain(r.diagnosis ? capitalise(r.diagnosis.trim()) : 'Not given for this case'), width - 28)
  const diagH = 38 + diagnosis.length * 15
  doc.setFillColor(...PANEL)
  doc.setDrawColor(...TEAL)
  doc.setLineWidth(1.2)
  doc.roundedRect(PAGE.margin, y, width, diagH, 6, 6, 'FD')
  y += 20
  text('FINAL DIAGNOSIS', PAGE.margin + 14, 8.5, 'bold', TEAL)
  y += 18
  doc.setFont('helvetica', 'bold')
  doc.setFontSize(12.5)
  doc.setTextColor(...INK)
  doc.text(diagnosis, PAGE.margin + 14, y, { lineHeightFactor: 1.2 })
  y += diagH - 38 + 26

  // ---- transcript
  text('TRANSCRIPT', PAGE.margin, 9, 'bold', TEAL)
  y += 8
  doc.setDrawColor(220, 224, 232)
  doc.setLineWidth(0.6)
  doc.line(PAGE.margin, y, PAGE.margin + width, y)
  y += 18

  const timeX = PAGE.margin
  const whoX = PAGE.margin + 42
  const sayX = PAGE.margin + 100
  const sayW = PAGE.margin + width - sayX
  const lineH = 13.5
  for (const turn of conversation) {
    doc.setFont('helvetica', 'normal')
    doc.setFontSize(10.5)
    const lines: string[] = doc.splitTextToSize(plain(turn.text), sayW)
    const blockH = lines.length * lineH
    if (y + blockH > PAGE.h - PAGE.margin - 20) {
      doc.addPage()
      y = PAGE.margin
    }
    const student = turn.role === 'doctor'
    text(clock(turn.at), timeX, 9, 'normal', MUTED)
    text(student ? 'Student' : 'Patient', whoX, 10.5, 'bold', student ? TEAL : INK)
    doc.setFont('helvetica', 'normal')
    doc.setFontSize(10.5)
    doc.setTextColor(...INK)
    doc.text(lines, sayX, y, { lineHeightFactor: lineH / 10.5 })
    y += blockH + 7
  }

  // ---- footer on every page
  const pages = doc.getNumberOfPages()
  for (let i = 1; i <= pages; i++) {
    doc.setPage(i)
    doc.setFont('helvetica', 'normal')
    doc.setFontSize(8)
    doc.setTextColor(...MUTED)
    doc.text(plain(`${p.name} · ${date}`), PAGE.margin, PAGE.h - 28)
    doc.text(`Page ${i} of ${pages}`, PAGE.w - PAGE.margin, PAGE.h - 28, { align: 'right' })
  }

  doc.save(`transcript_${p.name.replace(/[^\w-]+/g, '_')}_${now.toISOString().slice(0, 10)}.pdf`)
}

import type { jsPDF as JsPDF } from 'jspdf'
import type { Results, SessionInfo } from './api'

// The "Download transcript" PDF. Page 1 on: the Anamnesis header, who the patient was, the consultation, the
// final diagnosis and the conversation with times. Then, on a new page, the feedback: what went well and
// what to improve, the 12-point communication checklist and the key points. jsPDF is loaded only when the
// button is clicked, so the app stays small.

const PAGE = { w: 595.28, h: 841.89, margin: 50 } // A4 in points
type RGB = [number, number, number]
const INK: RGB = [20, 24, 43]
const MUTED: RGB = [107, 114, 128]
const TEAL: RGB = [13, 148, 136]
const PANEL: RGB = [243, 245, 249]
const GREEN: RGB = [16, 163, 127]
const ROSE: RGB = [214, 51, 132]
const AMBER: RGB = [217, 145, 6]
const GREY: RGB = [176, 182, 194]
type MarkKind = 'yes' | 'no' | 'partly' | 'na'
const MARK_COLOR: Record<MarkKind, RGB> = { yes: GREEN, no: ROSE, partly: AMBER, na: GREY }

/** jsPDF's built-in fonts only know Western characters: use plain quotes and dashes, drop the rest. */
function plain(text: string): string {
  return text
    .replace(/[‘’]/g, "'")
    .replace(/[“”]/g, '"')
    .replace(/[–—]/g, '-')
    .replace(/…/g, '...')
    .replace(/[^\x20-\xFF\n]/g, '')
}

/** The fact check joins the quotes for a fact's details with " … "; drop repeats, including a part that is
 *  already contained in a longer part ("…since I lost my husband. … since I lost my husband."). */
export function uniqueQuote(evidence: string): string {
  const norm = (t: string) => t.toLowerCase().replace(/[^a-z0-9']+/g, ' ').trim()
  const parts = [...new Set(evidence.split(/\s*…\s*/).map((part) => part.trim()).filter(Boolean))]
  return parts
    .filter((part, i) => !parts.some((other, j) => j !== i && other.length > part.length && norm(other).includes(norm(part))))
    .join(' … ')
}

function capitalise(text: string) {
  return text.charAt(0).toUpperCase() + text.slice(1)
}

function clock(seconds?: number) {
  if (seconds === undefined) return ''
  return `${String(Math.floor(seconds / 60)).padStart(2, '0')}:${String(Math.floor(seconds % 60)).padStart(2, '0')}`
}

/** The Anamnesis mark (frontend/src/Logo.tsx) drawn as vector shapes, `size` points wide. */
function drawLogo(doc: JsPDF, x: number, y: number, size: number) {
  const k = size / 48 // the logo is drawn on a 48 x 48 grid
  const from: RGB = [29, 233, 182]
  const to: RGB = [20, 99, 230]
  doc.saveGraphicsState()
  doc.roundedRect(x, y, size, size, 12 * k, 12 * k, null)
  doc.clip()
  doc.discardPath()
  const bands = 32 // the tile's gradient, as thin bands from teal (top) to blue (bottom)
  for (let i = 0; i < bands; i++) {
    const t = i / (bands - 1)
    doc.setFillColor(...(from.map((c, j) => Math.round(c + (to[j] - c) * t)) as RGB))
    doc.rect(x, y + (size * i) / bands, size, size / bands + 0.5, 'F')
  }
  doc.restoreGraphicsState()
  doc.setFillColor(255, 255, 255) // the speech bubble and its tail
  doc.roundedRect(x + 8.5 * k, y + 11.5 * k, 31 * k, 21.5 * k, 6.5 * k, 6.5 * k, 'F')
  doc.triangle(x + 13 * k, y + 31 * k, x + 21 * k, y + 32.5 * k, x + 13.4 * k, y + 38.5 * k, 'F')
  doc.setDrawColor(4, 16, 58) // the heartbeat line
  doc.setLineWidth(2.6 * k)
  doc.setLineCap('round')
  doc.setLineJoin('round')
  const pts: [number, number][] = [[12.5, 22.5], [18.5, 22.5], [20.9, 17.3], [24.5, 27.5], [27.1, 22.5], [35.5, 22.5]]
  for (let i = 1; i < pts.length; i++) {
    doc.line(x + pts[i - 1][0] * k, y + pts[i - 1][1] * k, x + pts[i][0] * k, y + pts[i][1] * k)
  }
  doc.setLineCap('butt')
  doc.setLineJoin('miter')
}

/** A small round mark: ✓ yes, ✗ no, ½ partly, – did not apply. (x, y) is the centre. */
function drawMark(doc: JsPDF, kind: MarkKind, x: number, y: number, r = 5.5) {
  doc.setFillColor(...MARK_COLOR[kind])
  doc.circle(x, y, r, 'F')
  doc.setDrawColor(255, 255, 255)
  doc.setLineWidth(1.3)
  doc.setLineCap('round')
  if (kind === 'yes') {
    doc.line(x - r * 0.45, y + r * 0.02, x - r * 0.12, y + r * 0.38)
    doc.line(x - r * 0.12, y + r * 0.38, x + r * 0.5, y - r * 0.35)
  } else if (kind === 'no') {
    doc.line(x - r * 0.38, y - r * 0.38, x + r * 0.38, y + r * 0.38)
    doc.line(x - r * 0.38, y + r * 0.38, x + r * 0.38, y - r * 0.38)
  } else if (kind === 'na') {
    doc.line(x - r * 0.4, y, x + r * 0.4, y)
  } else {
    doc.setFont('helvetica', 'bold')
    doc.setFontSize(r * 1.25)
    doc.setTextColor(255, 255, 255)
    doc.text('½', x, y + r * 0.42, { align: 'center' })
  }
  doc.setLineCap('butt')
}

export async function downloadTranscriptPdf(r: Results, session: SessionInfo): Promise<void> {
  const { jsPDF } = await import('jspdf')
  const doc = new jsPDF({ unit: 'pt', format: 'a4' })
  const p = session.patient
  const conversation = r.conversation ?? []
  const width = PAGE.w - 2 * PAGE.margin
  const bottom = PAGE.h - PAGE.margin - 20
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
  /** Wrapped text at (x, y); moves y below it. */
  const para = (value: string, x: number, w: number, size: number, style: 'normal' | 'bold' | 'italic', color = INK) => {
    doc.setFont('helvetica', style)
    doc.setFontSize(size)
    doc.setTextColor(...color)
    const lines: string[] = doc.splitTextToSize(plain(value), w)
    doc.text(lines, x, y, { lineHeightFactor: 1.3 })
    y += lines.length * size * 1.3
  }
  const linesOf = (value: string, w: number, size: number, style: 'normal' | 'bold' | 'italic' = 'normal') => {
    doc.setFont('helvetica', style)
    doc.setFontSize(size)
    return (doc.splitTextToSize(plain(value), w) as string[]).length
  }
  /** Start a new page if the next block (height h) doesn't fit. */
  const room = (h: number) => {
    if (y + h > bottom) {
      doc.addPage()
      y = PAGE.margin
    }
  }
  const sectionTitle = (title: string, right?: string) => {
    room(40)
    text(title.toUpperCase(), PAGE.margin, 9, 'bold', TEAL)
    if (right) {
      doc.setFont('helvetica', 'bold')
      doc.setFontSize(9)
      doc.setTextColor(...INK)
      doc.text(plain(right), PAGE.margin + width, y, { align: 'right' })
    }
    y += 8
    doc.setDrawColor(220, 224, 232)
    doc.setLineWidth(0.6)
    doc.line(PAGE.margin, y, PAGE.margin + width, y)
    y += 18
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

  // ---- brand
  drawLogo(doc, PAGE.margin, y - 4, 24)
  y += 13.5 // text baseline level with the middle of the logo
  text('Anamnesis', PAGE.margin + 32, 15, 'bold')
  doc.setFont('helvetica', 'normal')
  doc.setFontSize(9)
  doc.setTextColor(...MUTED)
  doc.text(plain(date), PAGE.margin + width, y, { align: 'right' })
  y += 16.5
  doc.setDrawColor(220, 224, 232)
  doc.setLineWidth(0.6)
  doc.line(PAGE.margin, y, PAGE.margin + width, y)
  y += 30

  // ---- title
  text('CONSULTATION TRANSCRIPT', PAGE.margin, 9, 'bold', TEAL)
  y += 24
  text(`${p.name}, ${age}`, PAGE.margin, 20, 'bold')
  y += 24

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
  const consultationRows: [string, string][] = [['Date', date]]
  if (last !== undefined) consultationRows.push(['Length', `${clock(last)} min`])
  panel('Consultation', consultationRows)

  // ---- final diagnosis (highlighted), with whether the student told the patient the right one
  doc.setFont('helvetica', 'bold')
  doc.setFontSize(12.5)
  const diagnosis: string[] = doc.splitTextToSize(plain(r.diagnosis ? capitalise(r.diagnosis.trim()) : 'Not given for this case'), width - 28)
  const check = r.too_short ? null : r.diagnosis_check
  const said = check?.stated ? `"${capitalise(check.stated)}"` : ''
  const verdict = check && {
    correct: { kind: 'yes' as MarkKind, head: 'Your diagnosis was correct', rest: said && ` - you told the patient ${said}` },
    partly: { kind: 'partly' as MarkKind, head: 'Your diagnosis was partly right', rest: said && ` - you told the patient ${said}` },
    incorrect: { kind: 'no' as MarkKind, head: 'Your diagnosis was incorrect', rest: said && ` - you told the patient ${said}` },
    not_stated: { kind: 'na' as MarkKind, head: 'You did not tell the patient a diagnosis', rest: '' },
  }[check.verdict]
  const verdictLines = verdict ? linesOf(verdict.head + verdict.rest, width - 48, 10, 'bold') : 0
  const diagH = 38 + diagnosis.length * 15 + (verdict ? 10 + verdictLines * 13 : 0)
  doc.setFillColor(...PANEL)
  doc.setDrawColor(...TEAL)
  doc.setLineWidth(1.2)
  doc.roundedRect(PAGE.margin, y, width, diagH, 6, 6, 'FD')
  const boxTop = y
  y += 20
  text('FINAL DIAGNOSIS', PAGE.margin + 14, 8.5, 'bold', TEAL)
  y += 18
  doc.setFont('helvetica', 'bold')
  doc.setFontSize(12.5)
  doc.setTextColor(...INK)
  doc.text(diagnosis, PAGE.margin + 14, y, { lineHeightFactor: 1.2 })
  y += diagnosis.length * 15
  if (verdict) {
    y += 8
    drawMark(doc, verdict.kind, PAGE.margin + 19.5, y - 3.5)
    doc.setFont('helvetica', 'bold')
    doc.setFontSize(10)
    doc.setTextColor(...MARK_COLOR[verdict.kind])
    const lines: string[] = doc.splitTextToSize(plain(verdict.head + verdict.rest), width - 48)
    doc.text(lines, PAGE.margin + 32, y, { lineHeightFactor: 1.3 })
  }
  y = boxTop + diagH + 26

  // ---- transcript
  sectionTitle('Transcript')
  const whoX = PAGE.margin + 42
  const sayX = PAGE.margin + 100
  const sayW = PAGE.margin + width - sayX
  const lineH = 13.5
  for (const turn of conversation) {
    doc.setFont('helvetica', 'normal')
    doc.setFontSize(10.5)
    const lines: string[] = doc.splitTextToSize(plain(turn.text), sayW)
    room(lines.length * lineH)
    const student = turn.role === 'doctor'
    text(clock(turn.at), PAGE.margin, 9, 'normal', MUTED)
    text(student ? 'Student' : 'Patient', whoX, 10.5, 'bold', student ? TEAL : INK)
    doc.setFont('helvetica', 'normal')
    doc.setFontSize(10.5)
    doc.setTextColor(...INK)
    doc.text(lines, sayX, y, { lineHeightFactor: lineH / 10.5 })
    y += lines.length * lineH + 7
  }

  // ---- feedback, on its own page
  const comm = r.communication?.total ? r.communication : null
  const points = r.coverage?.key_points ?? []
  const fb = r.feedback
  if (r.too_short) {  // fewer than 3 questions: no feedback, just say why
    room(40)
    y += 10
    para('Too little conversation to give feedback: ask the patient at least 3 questions to get feedback on your '
      + 'history taking, communication and diagnosis.', PAGE.margin, width, 10, 'italic', MUTED)
  } else if (fb || comm || points.length) {
    doc.addPage()
    y = PAGE.margin
    text('FEEDBACK', PAGE.margin, 9, 'bold', TEAL)
    y += 24
    text(`${p.name}, ${age}`, PAGE.margin, 20, 'bold')
    y += 26

    // headline numbers
    const stats: [string, string][] = []
    if (points.length) {
      const found = points.filter((k) => k.status === 'covered').length
      const partly = points.filter((k) => k.status === 'partial').length
      stats.push(['Key points found', `${found} of ${points.length}${partly ? ` (+${partly} partly)` : ''}`])
    }
    if (comm) stats.push(['Communication', `${comm.total.yes} of ${comm.total.applicable} points`])
    if (stats.length) {
      panel('Summary', stats)
      y += 12
    }

    const list = (title: string, items: string[], kind: MarkKind, examples: string[] = []) => {
      if (!items.length) return
      sectionTitle(title)
      items.forEach((item, i) => {
        const example = examples[i] ? `Try saying: “${examples[i]}”` : ''
        room(linesOf(item, width - 24, 10.5) * 13.65 + (example ? linesOf(example, width - 24, 10, 'italic') * 13 + 4 : 0) + 6)
        drawMark(doc, kind, PAGE.margin + 5.5, y - 3.5)
        para(item, PAGE.margin + 18, width - 24, 10.5, 'normal')
        if (example) {
          y += 4
          para(example, PAGE.margin + 18, width - 24, 10, 'italic', MUTED)
        }
        y += 6
      })
      y += 10
    }
    if (fb) {
      list('What went well', fb.strengths, 'yes')
      list('What to improve', fb.improvements, 'no', fb.try_saying)
    }

    if (comm) {
      sectionTitle('Communication (Calgary-Cambridge)', `${comm.total.yes} of ${comm.total.applicable} points`)
      for (const [group, label] of Object.entries(comm.group_labels)) {
        const count = comm.sections[group] ?? { yes: 0, applicable: 0 }
        room(80) // the section heading together with at least its first point
        text(label, PAGE.margin, 10.5, 'bold')
        doc.setFont('helvetica', 'normal')
        doc.setFontSize(10)
        doc.setTextColor(...MUTED)
        doc.text(`${count.yes}/${count.applicable}`, PAGE.margin + width, y, { align: 'right' })
        y += 16
        for (const item of comm.checklist.filter((c) => c.group === group)) {
          const h = 14 + (item.comment ? linesOf(item.comment, width - 30, 9) * 11.7 : 0)
          room(h + 4)
          drawMark(doc, item.rating === 'yes' ? 'yes' : item.rating === 'no' ? 'no' : 'na', PAGE.margin + 13.5, y - 3.5, 5)
          text(item.label, PAGE.margin + 26, 10, 'normal')
          y += 13
          if (item.comment) para(item.comment, PAGE.margin + 26, width - 30, 9, 'normal', MUTED)
          y += 5
        }
        y += 8
      }
      y += 6
    }

    if (points.length) {
      const found = points.filter((k) => k.status === 'covered').length
      sectionTitle('Key points', `${found} of ${points.length} found`)
      for (const point of points) {
        const facts = point.facts ?? []
        room(18 + (facts.length > 1 ? facts.length * 13 : 0))
        drawMark(doc, point.status === 'covered' ? 'yes' : point.status === 'partial' ? 'partly' : 'no', PAGE.margin + 5.5, y - 3.5)
        text(capitalise(point.label), PAGE.margin + 18, 10.5, 'bold')
        if (facts.length > 1 && point.found !== undefined) {
          doc.setFont('helvetica', 'normal')
          doc.setFontSize(9)
          doc.setTextColor(...MUTED)
          doc.text(`${point.found} of ${point.total} found`, PAGE.margin + width, y, { align: 'right' })
        }
        y += 15
        if (facts.length > 1) {
          for (const fact of facts) {
            const quote = fact.status !== 'not_covered' && fact.evidence ? ` - "${uniqueQuote(fact.evidence)}"` : ''
            room(linesOf(fact.clinical + quote, width - 40, 9) * 11.7 + 3)
            drawMark(doc, fact.status === 'covered' ? 'yes' : fact.status === 'partial' ? 'partly' : 'no', PAGE.margin + 23, y - 3, 3.8)
            para(capitalise(fact.clinical) + quote, PAGE.margin + 32, width - 40, 9, 'normal',
              fact.status === 'not_covered' ? MUTED : INK)
            y += 3
          }
        } else if (point.status !== 'not_covered' && point.evidence.length) {
          para(`"${uniqueQuote(point.evidence[0])}"`, PAGE.margin + 18, width - 24, 9, 'italic', MUTED)
        }
        y += 8
      }
    }
  }

  // ---- footer on every page
  const pages = doc.getNumberOfPages()
  for (let i = 1; i <= pages; i++) {
    doc.setPage(i)
    doc.setFont('helvetica', 'normal')
    doc.setFontSize(8)
    doc.setTextColor(...MUTED)
    doc.text(plain(`Anamnesis · ${p.name} · ${date}`), PAGE.margin, PAGE.h - 28)
    doc.text(`Page ${i} of ${pages}`, PAGE.w - PAGE.margin, PAGE.h - 28, { align: 'right' })
  }

  doc.save(`transcript_${p.name.replace(/[^\w-]+/g, '_')}_${now.toISOString().slice(0, 10)}.pdf`)
}

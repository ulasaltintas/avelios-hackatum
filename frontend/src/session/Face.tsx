import { useEffect, useRef } from 'react'
import type { OrbState } from './Orb'

/**
 * The patient's face, drawn inside the orb: brows, eyes and mouth follow the emotion of the sentence being
 * spoken, the mouth moves with the voice, and the eyes blink and drift so the patient looks alive while
 * listening. Everything is set straight on the SVG every frame (no React re-renders).
 */

type Pose = {
  raise: number // brows up (+) or down (-)
  tilt: number // inner ends of the brows up (+, worried/sad) or down (-, angry)
  eye: number // how open the eyes are, 1 = normal
  smile: number // mouth corners up (+) or down (-)
  width: number // mouth width, 1 = normal
  open: number // mouth open without speaking, 0..1
  gx: number // gaze, in face units
  gy: number
  blush: number // 0..1
}

const NEUTRAL: Pose = { raise: 0, tilt: 0, eye: 1, smile: 0.1, width: 1, open: 0, gx: 0, gy: 0, blush: 0 }

// Same labels as the patient brain's EMOTIONS (vip/prompts.py).
const POSES: Record<string, Partial<Pose>> = {
  neutral: {},
  anxious: { raise: 3, tilt: 4, eye: 1.25, smile: -0.3, width: 0.8, open: 0.1 },
  worried: { raise: 2, tilt: 5, smile: -0.5, width: 0.85, gy: 1 },
  in_pain: { raise: -1, tilt: 5, eye: 0.35, smile: -0.45, width: 1.2, open: 0.25 },
  tired: { raise: -1, eye: 0.45, smile: -0.15, width: 0.9, gy: 1 },
  embarrassed: { raise: 1, tilt: 3, eye: 0.85, smile: 0.2, width: 0.7, gx: -3, gy: 2, blush: 0.9 },
  irritated: { raise: -2, tilt: -6, eye: 0.7, smile: -0.35, width: 0.9 },
  sad: { raise: 1, tilt: 6, eye: 0.75, smile: -0.7, width: 0.8, gy: 2 },
  relieved: { raise: 1, tilt: 1, eye: 0.8, smile: 0.55 },
  amused: { raise: 1.5, tilt: -1, eye: 0.7, smile: 0.9, width: 1.15, open: 0.15 },
}

const KEYS = Object.keys(NEUTRAL) as (keyof Pose)[]

function target(emotion: string, state: OrbState): Pose {
  const p: Pose = { ...NEUTRAL, ...(POSES[emotion] ?? {}) }
  if (state === 'listening') {
    p.raise += 1 // attentive
    p.gx *= 0.3 // looks at the doctor
    p.gy = Math.min(p.gy, 0)
  } else if (state === 'thinking') {
    p.gx = -3
    p.gy = -3
    p.open = 0
  } else if (state === 'ended') {
    p.eye = 0.08
    p.open = 0
    p.smile = 0.1
  }
  return p
}

export default function Face({ emotion, state, level }: { emotion: string; state: OrbState; level: () => number }) {
  const browL = useRef<SVGPathElement>(null)
  const browR = useRef<SVGPathElement>(null)
  const eyeL = useRef<SVGEllipseElement>(null)
  const eyeR = useRef<SVGEllipseElement>(null)
  const mouth = useRef<SVGPathElement>(null)
  const blush = useRef<SVGGElement>(null)
  const live = useRef({ emotion, state, level })
  useEffect(() => {
    live.current = { emotion, state, level } // the animation loop reads the latest values
  })

  useEffect(() => {
    const pose: Pose = { ...NEUTRAL }
    let frame = 0
    let talk = 0 // smoothed mouth opening from the voice
    let nextBlink = performance.now() + 1500
    let blinkStart = -1
    let dart = { x: 0, y: 0, at: 0 }

    const tick = (now: number) => {
      const { emotion, state, level } = live.current
      const goal = target(emotion, state)
      for (const k of KEYS) pose[k] += (goal[k] - pose[k]) * 0.09 // ~300 ms to change expression

      // Mouth: follows the patient's loudness; without a measured level (browser voice) it still moves.
      let lvl = state === 'speaking' ? level() : 0
      if (state === 'speaking' && lvl < 0.01) lvl = 0.25 + 0.25 * Math.sin(now / 90) * Math.sin(now / 37)
      talk += (lvl - talk) * (lvl > talk ? 0.5 : 0.2)

      // Blinks: tired blinks slower and more often.
      const tired = emotion === 'tired'
      const blinkLen = tired ? 320 : 150
      if (blinkStart < 0 && now > nextBlink && state !== 'ended') blinkStart = now
      let blink = 1
      if (blinkStart >= 0) {
        const t = (now - blinkStart) / blinkLen
        blink = t < 1 ? Math.abs(1 - 2 * t) : 1
        if (t >= 1) {
          blinkStart = -1
          nextBlink = now + (tired ? 1500 : 2500) + Math.random() * 3500
        }
      }

      // Small eye movements; an anxious patient's eyes dart around.
      if (now > dart.at) {
        const r = emotion === 'anxious' ? 3 : 1
        dart = { x: (Math.random() - 0.5) * 2 * r, y: (Math.random() - 0.5) * r, at: now + 600 + Math.random() * 1800 }
      }
      const gx = pose.gx + dart.x * 0.6
      const gy = pose.gy + dart.y * 0.6

      // Eyes
      const ry = Math.max(0.25, 4.2 * pose.eye * blink)
      for (const [el, cx] of [[eyeL.current, 38], [eyeR.current, 62]] as const) {
        el?.setAttribute('cx', (cx + gx).toFixed(2))
        el?.setAttribute('cy', (45 + gy).toFixed(2))
        el?.setAttribute('ry', ry.toFixed(2))
      }

      // Brows: outer end, then inner end (nearer the middle).
      const by = 35 - pose.raise
      const inner = by - pose.tilt * 0.9
      const outer = by + pose.tilt * 0.35
      browL.current?.setAttribute('d', `M31 ${outer.toFixed(2)} Q37.5 ${(Math.min(inner, outer) - 1.5).toFixed(2)} 44 ${inner.toFixed(2)}`)
      browR.current?.setAttribute('d', `M69 ${outer.toFixed(2)} Q62.5 ${(Math.min(inner, outer) - 1.5).toFixed(2)} 56 ${inner.toFixed(2)}`)

      // Mouth: upper lip and lower lip as two curves; it opens with the voice.
      const w = 9 * pose.width * (1 - talk * 0.15)
      const my = 63
      const corner = my - pose.smile * 4
      const mid = my + pose.smile * 8
      const open = Math.min(1, pose.open + talk * 1.4) * 9
      mouth.current?.setAttribute(
        'd',
        `M${(50 - w).toFixed(2)} ${corner.toFixed(2)} Q50 ${(mid - open * 0.25).toFixed(2)} ${(50 + w).toFixed(2)} ${corner.toFixed(2)} ` +
          `Q50 ${(mid + open).toFixed(2)} ${(50 - w).toFixed(2)} ${corner.toFixed(2)} Z`,
      )

      blush.current?.setAttribute('opacity', (pose.blush * 0.8).toFixed(2))
      frame = requestAnimationFrame(tick)
    }
    frame = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(frame)
  }, [])

  return (
    <svg className="orb-face" viewBox="0 0 100 100" aria-hidden>
      <g ref={blush} opacity="0">
        <ellipse cx="30" cy="56" rx="6" ry="3.5" fill="#f06bd8" />
        <ellipse cx="70" cy="56" rx="6" ry="3.5" fill="#f06bd8" />
      </g>
      <g fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round">
        <path ref={browL} />
        <path ref={browR} />
        <path ref={mouth} fill="currentColor" fillOpacity="0.85" />
      </g>
      <ellipse ref={eyeL} cx="38" cy="45" rx="3.2" ry="4.2" fill="currentColor" />
      <ellipse ref={eyeR} cx="62" cy="45" rx="3.2" ry="4.2" fill="currentColor" />
    </svg>
  )
}

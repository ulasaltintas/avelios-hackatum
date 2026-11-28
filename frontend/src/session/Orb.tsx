import { useEffect, useRef } from 'react'
import Face from './Face'

export type OrbState = 'idle' | 'listening' | 'thinking' | 'speaking' | 'ended'

/**
 * The voice-mode orb: breathes when idle, glows with the doctor's microphone while recording, swirls
 * while the patient thinks, and swells with the patient's voice while they speak.
 * The patient's face sits inside it (Face.tsx).
 * level() is read every frame (0..1); without real levels the CSS animation for the state still runs.
 */
export default function Orb({
  state,
  emotion,
  level,
  onClick,
  disabled,
}: {
  state: OrbState
  emotion: string // the patient's current emotion, shown on the face
  level: () => number
  onClick: () => void
  disabled: boolean
}) {
  const ref = useRef<HTMLButtonElement>(null)
  const levelRef = useRef(level)
  useEffect(() => {
    levelRef.current = level // the animation loop reads the latest level function
  })

  useEffect(() => {
    let frame = 0
    let smooth = 0
    const tick = () => {
      const target = levelRef.current()
      smooth += (target - smooth) * (target > smooth ? 0.35 : 0.08) // fast attack, slow release
      ref.current?.style.setProperty('--lvl', smooth.toFixed(3))
      frame = requestAnimationFrame(tick)
    }
    frame = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(frame)
  }, [])

  const label = {
    idle: 'Press to talk',
    listening: 'Stop recording',
    thinking: 'Patient is thinking',
    speaking: 'Interrupt and talk',
    ended: 'Consultation ended',
  }[state]

  return (
    <button
      ref={ref}
      type="button"
      className={`orb orb-${state}`}
      aria-label={label}
      title={state === 'idle' || state === 'speaking' ? 'Press to talk (or press Space)' : label}
      disabled={disabled}
      onClick={onClick}
    >
      <span className="orb-glow" aria-hidden />
      <span className="orb-body" aria-hidden>
        <span className="orb-cloud orb-cloud-a" />
        <span className="orb-cloud orb-cloud-b" />
        <span className="orb-cloud orb-cloud-c" />
        <Face emotion={emotion} state={state} level={level} />
      </span>
    </button>
  )
}

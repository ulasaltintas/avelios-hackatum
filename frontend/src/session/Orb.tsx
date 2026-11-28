import { useEffect, useRef } from 'react'

export type OrbState = 'idle' | 'listening' | 'thinking' | 'speaking' | 'ended'

/**
 * The voice-mode orb: breathes when idle, glows with the doctor's microphone while they hold it, swirls
 * while the patient thinks, and swells with the patient's voice while they speak.
 * level() is read every frame (0..1); without real levels the CSS animation for the state still runs.
 */
export default function Orb({
  state,
  level,
  onPressStart,
  onPressEnd,
  disabled,
}: {
  state: OrbState
  level: () => number
  onPressStart: () => void
  onPressEnd: () => void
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
    idle: 'Hold to talk',
    listening: 'Listening',
    thinking: 'Patient is thinking',
    speaking: 'Patient is speaking',
    ended: 'Consultation ended',
  }[state]

  return (
    <button
      ref={ref}
      type="button"
      className={`orb orb-${state}`}
      aria-label={state === 'idle' ? 'Hold to talk' : label}
      title={state === 'idle' || state === 'speaking' ? 'Hold to talk (or hold Space)' : label}
      disabled={disabled}
      onPointerDown={(e) => {
        e.preventDefault()
        onPressStart()
      }}
      onPointerUp={onPressEnd}
      onPointerLeave={() => state === 'listening' && onPressEnd()}
    >
      <span className="orb-glow" aria-hidden />
      <span className="orb-body" aria-hidden>
        <span className="orb-cloud orb-cloud-a" />
        <span className="orb-cloud orb-cloud-b" />
        <span className="orb-cloud orb-cloud-c" />
      </span>
    </button>
  )
}

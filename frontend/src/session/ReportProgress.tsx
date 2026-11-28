import { useEffect, useState } from 'react'
import Icon from '../Icon'
import type { ReportProgress as Progress } from './api'

// The report takes about 10-25 s: the key-fact check, the communication checklist and the diagnosis check
// run at the same time (the checklist, ~5-15 s, is usually the slowest), then the written feedback (~7 s),
// which reads all their results. The server tells us when each step is done;
// between those moments the bar creeps on, so it never looks stuck, but it only fills up when the report
// has really arrived.
const CREEP_SECONDS = 12 // how fast the bar creeps towards the next checkpoint
const MAX_BEFORE_DONE = 0.96

export default function ReportProgress({ progress }: { progress: Progress | null }) {
  const [started] = useState(() => Date.now())
  const [now, setNow] = useState(started)
  const [mark, setMark] = useState({ done: 0, at: started }) // when the last step finished
  const done = progress?.done.length ?? 0
  if (done !== mark.done) setMark({ done, at: now }) // a step finished: restart the creep from here

  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 200)
    return () => clearInterval(id)
  }, [])

  const steps = progress?.steps ?? []
  const total = Math.max(steps.length, 1)
  const creep = 0.9 * (1 - Math.exp(-(now - mark.at) / 1000 / CREEP_SECONDS))
  const percent = Math.round(100 * Math.min(MAX_BEFORE_DONE, (Math.min(done, total) + creep) / total))
  const seconds = Math.round((now - started) / 1000)
  const allDone = steps.length > 0 && done >= steps.length

  return (
    <div className="fixed inset-0 z-20 grid place-items-center bg-navy-950/80 px-4">
      <div className="w-full max-w-md rounded-2xl border border-white/10 bg-navy-900/90 p-6 shadow-2xl">
        <h2 className="text-lg font-semibold">
          {allDone ? 'Putting your report together…' : 'Formulating your report…'}
        </h2>
        <p className="mt-1 text-sm text-white/65">This usually takes 15-30 seconds.</p>

        <div
          role="progressbar"
          aria-label="Report progress"
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={percent}
          className="mt-5 h-2.5 overflow-hidden rounded-full bg-white/10"
        >
          <div
            className="h-full rounded-full bg-gradient-to-r from-mint to-azure transition-[width] duration-300 ease-out"
            style={{ width: `${percent}%` }}
          />
        </div>
        <div className="mt-2 flex justify-between text-xs text-white/60">
          <span>{percent}%</span>
          <span>{seconds}s</span>
        </div>

        {steps.length > 0 && (
          <ul className="mt-5 space-y-2 text-sm">
            {steps.map((step) => {
              const finished = progress?.done.includes(step.id)
              return (
                <li key={step.id} className={`flex items-center gap-3 ${finished ? 'text-white/80' : 'text-white/65'}`}>
                  {finished ? (
                    <span className="grid h-5 w-5 place-items-center rounded-full bg-mint text-navy-950">
                      <Icon name="check" className="h-3.5 w-3.5" />
                    </span>
                  ) : (
                    <span className="h-5 w-5 animate-spin rounded-full border-2 border-mint/30 border-t-mint" />
                  )}
                  {step.label}
                </li>
              )
            })}
          </ul>
        )}
      </div>
    </div>
  )
}

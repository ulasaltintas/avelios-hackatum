import Icon from '../Icon'

// The usual parts of a history, for students who like to fill in as they go.
const OUTLINE = [
  'Presenting complaint:',
  'History of the complaint:',
  'Past medical history:',
  'Medication / allergies:',
  'Family history:',
  'Social history:',
  'Ideas, concerns, expectations:',
  'Working diagnosis:',
].join('\n\n')

/** The student's private notepad during a consultation: beside the conversation on wide screens, over it on
 *  phones. Notes stay until the next patient and are never sent anywhere or scored. */
export default function Notes({
  text,
  onChange,
  onClose,
}: {
  text: string
  onChange: (text: string) => void
  onClose: () => void
}) {
  return (
    <aside
      aria-label="Notes"
      className="fixed inset-y-0 right-0 z-30 flex w-full max-w-sm flex-col border-l border-white/10 bg-navy-900 shadow-2xl lg:static lg:z-auto lg:w-80 lg:max-w-none lg:bg-navy-900/60 lg:shadow-none xl:w-96"
    >
      <div className="flex items-center justify-between gap-3 border-b border-white/10 px-4 py-3">
        <div>
          <h2 className="text-base font-semibold">Notes</h2>
          <p className="text-xs text-white/55">Only for you: not sent or scored</p>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close notes"
          title="Close notes"
          className="grid h-8 w-8 place-items-center rounded-full text-white/65 transition hover:bg-white/5 hover:text-white"
        >
          <Icon name="cross" className="h-4 w-4" />
        </button>
      </div>
      <textarea
        value={text}
        onChange={(e) => onChange(e.target.value)}
        onKeyDown={(e) => e.key === 'Escape' && onClose()}
        placeholder="Jot down what the patient tells you…"
        aria-label="Your notes"
        spellCheck
        className="min-h-0 flex-1 resize-none bg-transparent px-4 py-3 text-sm leading-relaxed text-white placeholder:text-white/40 focus:outline-none"
      />
      {!text.trim() && (
        <div className="border-t border-white/10 px-4 py-3">
          <button
            type="button"
            onClick={() => onChange(OUTLINE + '\n')}
            className="text-sm font-medium text-mint transition hover:text-mint-soft"
          >
            Use a history outline
          </button>
        </div>
      )}
    </aside>
  )
}

/** The Anamnesis mark: a speech bubble with a heartbeat in it (history taking is a medical conversation).
 * The same drawing as public/favicon.svg. */
export default function Logo({ className = 'h-8 w-8' }: { className?: string }) {
  return (
    <svg viewBox="0 0 48 48" fill="none" className={className} aria-hidden>
      <defs>
        <linearGradient id="anamnesis-tile" x1="4" y1="2" x2="44" y2="46" gradientUnits="userSpaceOnUse">
          <stop offset="0" stopColor="#1de9b6" />
          <stop offset="1" stopColor="#1463e6" />
        </linearGradient>
      </defs>
      <rect width="48" height="48" rx="12" fill="url(#anamnesis-tile)" />
      <path
        d="M15 11.5h18a6.5 6.5 0 0 1 6.5 6.5v8.5A6.5 6.5 0 0 1 33 33H20.5l-6.8 5.6c-.6.5-1.5 0-1.4-.8l.7-5A6.5 6.5 0 0 1 8.5 26.5V18A6.5 6.5 0 0 1 15 11.5z"
        fill="#fff"
      />
      <path
        d="M12.5 22.5h6l2.4-5.2 3.6 10.2 2.6-5h8.4"
        stroke="#04103a"
        strokeWidth="2.6"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  )
}

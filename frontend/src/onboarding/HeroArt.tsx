/** Start-screen illustration: a student doctor talking to a robot patient (in a hospital gown), with the
 * conversation and the feedback card appearing one after another. Flat vector, the app's own palette. */
export default function HeroArt({ className = '' }: { className?: string }) {
  const delay = (s: number) => ({ animationDelay: `${s}s` })
  return (
    <svg
      viewBox="0 0 560 500"
      className={className}
      role="img"
      aria-label="A medical student asks a robot patient what brings them in; the robot answers, and a feedback card appears"
    >
      <defs>
        <linearGradient id="hero-robot-head" x1="340" y1="190" x2="460" y2="294" gradientUnits="userSpaceOnUse">
          <stop offset="0" stopColor="#7af5d6" />
          <stop offset="0.55" stopColor="#1de9b6" />
          <stop offset="1" stopColor="#0fa3a3" />
        </linearGradient>
        <pattern id="hero-gown" width="18" height="18" patternUnits="userSpaceOnUse">
          <rect width="18" height="18" fill="#dbe8ff" />
          <circle cx="9" cy="9" r="2" fill="#9db6e6" />
        </pattern>
        <linearGradient id="hero-desk" x1="0" y1="0" x2="560" y2="0" gradientUnits="userSpaceOnUse">
          <stop offset="0" stopColor="#0a1f5c" stopOpacity="0" />
          <stop offset="0.1" stopColor="#0a1f5c" />
          <stop offset="0.9" stopColor="#0a1f5c" />
          <stop offset="1" stopColor="#0a1f5c" stopOpacity="0" />
        </linearGradient>
        <linearGradient id="hero-desk-edge" x1="0" y1="0" x2="560" y2="0" gradientUnits="userSpaceOnUse">
          <stop offset="0" stopColor="#1de9b6" stopOpacity="0" />
          <stop offset="0.5" stopColor="#1de9b6" stopOpacity="0.45" />
          <stop offset="1" stopColor="#1de9b6" stopOpacity="0" />
        </linearGradient>
        <clipPath id="hero-scene">
          <rect width="560" height="500" rx="28" />
        </clipPath>
      </defs>

      <g clipPath="url(#hero-scene)">
        {/* the room: a soft disc and a few medical crosses */}
        <circle cx="280" cy="310" r="230" fill="#0a1f5c" opacity="0.55" />
        {[
          [70, 150],
          [505, 205],
          [255, 175],
        ].map(([x, y]) => (
          <path
            key={`${x}-${y}`}
            d={`M${x - 7} ${y}h14M${x} ${y - 7}v14`}
            stroke="#1de9b6"
            strokeWidth="3"
            strokeLinecap="round"
            opacity="0.35"
          />
        ))}

        {/* ---- the student doctor ---- */}
        <g>
          <path d="M86 500C86 365 110 318 170 312C230 318 254 365 254 500Z" fill="#eef7f5" />
          <path d="M148 314L170 356L192 314Z" fill="#0fa3a3" />
          <path d="M148 314L160 384M192 314L180 384" stroke="#c9dcd8" strokeWidth="3" strokeLinecap="round" />
          <rect x="158" y="286" width="24" height="24" rx="6" fill="#d9a07c" />
          <circle cx="130" cy="254" r="8" fill="#d9a07c" />
          <circle cx="170" cy="250" r="42" fill="#e9b48f" />
          <path
            d="M127 250C120 205 154 192 178 196C208 200 220 224 214 244C200 226 172 222 150 232C140 237 132 243 127 250Z"
            fill="#1b2340"
          />
          <circle cx="182" cy="250" r="4.5" fill="#1b2340" />
          <circle cx="202" cy="250" r="4.5" fill="#1b2340" />
          <path d="M184 268Q194 275 204 267" stroke="#1b2340" strokeWidth="3" strokeLinecap="round" fill="none" />
          {/* stethoscope */}
          <path
            d="M146 318C138 350 150 372 170 376C190 372 202 350 194 318M170 376C172 398 184 412 200 416"
            stroke="#1f2a4d"
            strokeWidth="5"
            strokeLinecap="round"
            fill="none"
          />
          <circle cx="204" cy="418" r="9" fill="#8a97b5" stroke="#1f2a4d" strokeWidth="4" />
          <rect x="210" y="356" width="26" height="16" rx="3" fill="#1463e6" />
          <path d="M215 364h16" stroke="#fff" strokeWidth="2" strokeLinecap="round" />
        </g>

        {/* ---- the robot patient ---- */}
        <g>
          <path d="M316 500C316 370 342 312 400 308C458 312 484 370 484 500Z" fill="url(#hero-gown)" />
          <path d="M384 310L400 338L416 310" stroke="#7f9bd1" strokeWidth="3" strokeLinejoin="round" fill="none" />
          <rect x="386" y="290" width="28" height="22" rx="4" fill="#0f2c7a" />
          <path d="M400 190V170" stroke="#0f2c7a" strokeWidth="4" strokeLinecap="round" />
          <circle className="hero-pulse" cx="400" cy="163" r="8" fill="#f06bd8" />
          <rect x="330" y="224" width="14" height="36" rx="6" fill="#0fa3a3" />
          <rect x="456" y="224" width="14" height="36" rx="6" fill="#0fa3a3" />
          <rect x="340" y="190" width="120" height="104" rx="34" fill="url(#hero-robot-head)" />
          <rect x="354" y="212" width="92" height="62" rx="22" fill="#04103a" />
          <g className="hero-blink">
            <ellipse cx="383" cy="238" rx="6" ry="7.5" fill="#1de9b6" />
            <ellipse cx="409" cy="238" rx="6" ry="7.5" fill="#1de9b6" />
          </g>
          <path d="M386 256Q396 262 406 256" stroke="#1de9b6" strokeWidth="3.5" strokeLinecap="round" fill="none" />
        </g>

        {/* the patient's vitals, a small monitor chip */}
        <g className="hero-pop" style={delay(1.2)}>
          <rect x="462" y="330" width="86" height="40" rx="12" fill="#04103a" stroke="#1de9b6" strokeOpacity="0.4" />
          <path
            d="M472 352h12l5-10 7 20 5-10h8"
            stroke="#1de9b6"
            strokeWidth="2.5"
            strokeLinecap="round"
            strokeLinejoin="round"
            fill="none"
          />
          <text x="516" y="356" fontSize="13" fontWeight="700" fill="#f4fbf9">
            92
          </text>
        </g>

        {/* the desk */}
        <rect x="0" y="452" width="560" height="48" fill="url(#hero-desk)" />
        <path d="M0 452h560" stroke="url(#hero-desk-edge)" strokeWidth="2" />

        {/* the conversation */}
        <g className="hero-pop" style={delay(0.3)}>
          <rect x="16" y="24" width="250" height="60" rx="20" fill="#ffffff" />
          <path d="M150 82L162 112L176 82Z" fill="#ffffff" />
          <text x="36" y="60" fontSize="17" fontWeight="600" fill="#04103a">
            What brings you in today?
          </text>
        </g>
        <g className="hero-pop" style={delay(1)}>
          <rect x="282" y="80" width="262" height="60" rx="20" fill="#1de9b6" />
          <path d="M452 138L468 160L478 138Z" fill="#1de9b6" />
          <text x="302" y="116" fontSize="17" fontWeight="600" fill="#04103a">
            My chest feels tight…
          </text>
        </g>

        {/* the result */}
        <g className="hero-float">
          <g className="hero-pop" style={delay(1.8)}>
            <rect x="186" y="400" width="188" height="64" rx="18" fill="#ffffff" />
            <circle cx="218" cy="432" r="15" fill="#1de9b6" />
            <path
              d="M211 432l5 5 9-10"
              stroke="#04103a"
              strokeWidth="3"
              strokeLinecap="round"
              strokeLinejoin="round"
              fill="none"
            />
            <text x="242" y="427" fontSize="15" fontWeight="700" fill="#04103a">
              Feedback ready
            </text>
            <text x="242" y="447" fontSize="12.5" fill="#4a5a7a">
              3.5 / 4 key points
            </text>
          </g>
        </g>
      </g>
    </svg>
  )
}

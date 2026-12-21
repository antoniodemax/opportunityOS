// Brand: "the opening". A ring with a gap at the top right and a pale-sky dot rising out of
// it: a door opening onto an opportunity. Same geometry as public/favicon.svg.

interface LogoMarkProps {
  readonly className?: string
}

/** The mark on its sky tile. Decorative: pair it with the wordmark or an aria-label. */
export function LogoMark({ className = 'size-8' }: LogoMarkProps) {
  return (
    <svg viewBox="0 0 32 32" aria-hidden="true" className={`shrink-0 ${className}`}>
      <defs>
        <linearGradient id="oo-sky" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="#1786b4" />
          <stop offset="1" stopColor="#04202e" />
        </linearGradient>
      </defs>
      <rect width="32" height="32" rx="8" fill="url(#oo-sky)" />
      <rect x="0.5" y="0.5" width="31" height="31" rx="7.5" fill="none" stroke="#9bd5ee" strokeOpacity="0.35" />
      <path
        d="M22.88 15.61A8 8 0 1 1 16.39 9.12"
        fill="none"
        stroke="#ffffff"
        strokeWidth="3.5"
        strokeLinecap="round"
      />
      <circle cx="23.5" cy="8.5" r="3" fill="#9bd5ee" />
    </svg>
  )
}

/** Mark plus wordmark, for the sidebar and auth screens. */
export function Logo({ compact = false }: { readonly compact?: boolean }) {
  return (
    <span className="flex items-center gap-2.5">
      <LogoMark />
      {!compact && (
        <span className="text-[1.0625rem] leading-none font-bold tracking-[-0.02em] text-ink">
          Opportunity<span className="font-medium text-ink-muted"> OS</span>
        </span>
      )}
    </span>
  )
}

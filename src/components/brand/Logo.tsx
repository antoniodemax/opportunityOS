// Brand: "the opening". A ring with a gap at the top right and a marigold dot rising out of
// it: a door opening onto an opportunity. Same geometry as public/favicon.svg.

interface LogoMarkProps {
  readonly className?: string
}

/** The mark on its acacia tile. Decorative: pair it with the wordmark or an aria-label. */
export function LogoMark({ className = 'size-8' }: LogoMarkProps) {
  return (
    <svg viewBox="0 0 32 32" aria-hidden="true" className={`shrink-0 ${className}`}>
      <rect width="32" height="32" rx="8" fill="#0f7a5f" />
      <path
        d="M22.88 15.61A8 8 0 1 1 16.39 9.12"
        fill="none"
        stroke="#ffffff"
        strokeWidth="3.5"
        strokeLinecap="round"
      />
      <circle cx="23.5" cy="8.5" r="3" fill="#e9a23b" />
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

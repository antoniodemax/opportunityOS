import type { ButtonHTMLAttributes, ReactNode } from 'react'

type Variant = 'primary' | 'quiet'

const base =
  'inline-flex min-h-11 items-center justify-center gap-2 rounded-[3px] px-4 font-mono text-xs font-semibold uppercase tracking-[0.12em] transition-colors disabled:cursor-not-allowed disabled:opacity-60'

const variants: Record<Variant, string> = {
  primary: 'bg-ink text-canvas hover:bg-signal hover:text-signal-ink',
  quiet: 'border border-line-strong text-ink hover:border-signal hover:text-signal',
}

interface ButtonProps extends Omit<ButtonHTMLAttributes<HTMLButtonElement>, 'className' | 'style'> {
  readonly variant?: Variant
  readonly children: ReactNode
}

export function Button({ variant = 'primary', type = 'button', children, ...rest }: ButtonProps) {
  return (
    <button type={type} className={`${base} ${variants[variant]}`} {...rest}>
      {children}
    </button>
  )
}

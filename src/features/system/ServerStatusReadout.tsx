import type { MetaFeatures, RegistrationMode } from '../../api/meta.ts'

type Tone = 'ok' | 'off' | 'unknown'

interface Row {
  readonly name: string
  readonly value: string
  readonly tone: Tone
}

const REGISTRATION_LABEL: Record<RegistrationMode, string> = {
  closed: 'Closed',
  invite_only: 'Invite only',
  open: 'Open',
}

function rows(features: MetaFeatures): Row[] {
  return [
    {
      name: 'Registration',
      value: REGISTRATION_LABEL[features.registrationMode],
      tone: features.registrationMode === 'closed' ? 'off' : 'ok',
    },
    { name: 'Email delivery', value: features.email ? 'Configured' : 'Not configured', tone: features.email ? 'ok' : 'off' },
    { name: 'AI features', value: features.ai ? 'Enabled' : 'Not enabled', tone: features.ai ? 'ok' : 'off' },
    {
      name: 'Per-IP rate limits',
      value: features.ipLimits === null ? 'Not reported' : features.ipLimits ? 'On' : 'Off',
      tone: features.ipLimits === null ? 'unknown' : features.ipLimits ? 'ok' : 'off',
    },
    {
      name: 'Job sources',
      value: features.sources === null ? 'Not reported' : features.sources.length === 0 ? 'None' : features.sources.join(', '),
      tone: features.sources === null ? 'unknown' : features.sources.length === 0 ? 'off' : 'ok',
    },
    {
      name: 'Policy versions',
      value:
        features.policyVersions === null
          ? 'Not reported'
          : `Terms ${features.policyVersions.terms} · Privacy ${features.policyVersions.privacy}`,
      tone: features.policyVersions === null ? 'unknown' : 'ok',
    },
  ]
}

const TONE_DOT: Record<Tone, string> = {
  ok: 'bg-ok',
  off: 'border border-line-strong bg-transparent',
  unknown: 'bg-line-strong',
}

/** Exactly what EP-META-01 returned, row by row. "Not reported" is never filled in. */
export function ServerStatusReadout({ features }: { readonly features: MetaFeatures }) {
  return (
    <dl className="divide-y divide-line border-y border-line">
      {rows(features).map((row) => (
        <div key={row.name} className="flex items-baseline justify-between gap-4 py-2.5">
          <dt className="flex items-center gap-2.5 text-sm text-ink-muted">
            <span aria-hidden="true" className={`size-2 shrink-0 rounded-full ${TONE_DOT[row.tone]}`} />
            {row.name}
          </dt>
          <dd className={`text-right font-mono text-xs ${row.tone === 'unknown' ? 'text-ink-faint' : 'text-ink'}`}>
            {row.value}
          </dd>
        </div>
      ))}
    </dl>
  )
}

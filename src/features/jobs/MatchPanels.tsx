// Fit and eligibility, shown as two separate panels (FR-MATCH-3.1; docs/MATCHING.md).
import type { Eligibility, Evidence, FitDetail } from '../../api/jobs.ts'
import { SafeText } from '../../components/content/SafeContent.tsx'
import { Panel } from '../../components/ui/Panel.tsx'
import { UNTRUSTED_LINK_REL, UNTRUSTED_LINK_TARGET } from '../../lib/safeContent.ts'
import { ToneChip } from './JobBits.tsx'
import {
  componentRow,
  constraintLabel,
  constraintStatusDisplay,
  FIT_DISCLAIMER,
  fitHeadline,
  highFitWarning,
  notApplicableNote,
  overallEligibilityDisplay,
  safeExternalUrl,
} from './matchDisplay.ts'

export function EvidenceList({ evidence }: { readonly evidence: readonly Evidence[] }) {
  if (evidence.length === 0) return null
  return (
    <ul className="mt-1 space-y-1 text-xs text-ink-muted">
      {evidence.map((e, i) => {
        const href = safeExternalUrl(e.url)
        return (
          <li key={i}>
            <span className="label mr-1">
              <SafeText text={e.source} max={60} />
            </span>
            {e.quote !== null && e.quote !== '' && (
              <q className="text-ink">
                <SafeText text={e.quote} max={300} />
              </q>
            )}
            {href !== null && (
              <>
                {' '}
                <a href={href} rel={UNTRUSTED_LINK_REL} target={UNTRUSTED_LINK_TARGET} referrerPolicy="no-referrer" className="text-signal underline">
                  source<span className="sr-only"> (opens in a new tab)</span>
                </a>
              </>
            )}
          </li>
        )
      })}
    </ul>
  )
}

interface FitPanelProps {
  readonly fit: FitDetail | null
  readonly algoVersion: string | null
  readonly profileRevision: number | null
}

export function FitPanel({ fit, algoVersion, profileRevision }: FitPanelProps) {
  const scored = fit?.components.filter((c) => c.scored).length ?? 0
  const headline = fitHeadline(fit?.score ?? null, scored, fit?.components.length ?? null)
  return (
    <Panel label="Fit" heading={headline.label} headingLevel={2} id="fit">
      <p className="text-sm text-ink-muted">{headline.detail}</p>
      <p className="mt-2 text-sm text-ink">{FIT_DISCLAIMER}</p>
      {fit === null ? (
        <p className="mt-3 text-sm text-ink-muted">
          No fit was computed for this job. Add profile facts so components can be scored; missing data is never counted as
          zero.
        </p>
      ) : (
        <div className="mt-4 overflow-x-auto">
          <table className="w-full min-w-[32rem] text-left text-sm">
            <caption className="sr-only">Fit components: weight, value out of 100, and the reasons</caption>
            <thead>
              <tr className="border-b border-line">
                <th scope="col" className="label py-2 pr-3 font-normal">Component</th>
                <th scope="col" className="label py-2 pr-3 font-normal">Weight</th>
                <th scope="col" className="label py-2 pr-3 font-normal">Value / 100</th>
                <th scope="col" className="label py-2 font-normal">Why</th>
              </tr>
            </thead>
            <tbody>
              {fit.components.map((c) => {
                const row = componentRow(c)
                return (
                  <tr key={row.key} className="border-b border-line align-top last:border-b-0">
                    <th scope="row" className="py-2 pr-3 font-semibold text-ink">{row.label}</th>
                    <td className="py-2 pr-3 font-mono">{row.weight}</td>
                    <td className={`py-2 pr-3 font-mono ${row.scored ? 'text-ink' : 'text-ink-muted italic'}`}>{row.value}</td>
                    <td className="py-2 text-ink-muted">
                      {row.note !== '' && (
                        <p>
                          <SafeText text={row.note} max={400} />
                        </p>
                      )}
                      {c.matched.length > 0 && (
                        <p>
                          Matched: <SafeText text={c.matched.join(', ')} max={400} />
                        </p>
                      )}
                      {c.missing.length > 0 && (
                        <p>
                          Missing: <SafeText text={c.missing.join(', ')} max={400} />
                        </p>
                      )}
                      <EvidenceList evidence={c.evidence} />
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
      <p className="mt-3 font-mono text-xs text-ink-faint">
        Algorithm {algoVersion ?? 'not reported'} · profile revision {profileRevision ?? 'not reported'}
      </p>
    </Panel>
  )
}

interface EligibilityPanelProps {
  readonly eligibility: Eligibility | null
  readonly fitScore: number | null
  readonly highFitThreshold: number
}

export function EligibilityPanel({ eligibility, fitScore, highFitThreshold }: EligibilityPanelProps) {
  const overall = overallEligibilityDisplay(eligibility?.overall ?? null)
  const warning = highFitWarning(fitScore, eligibility?.overall ?? null, highFitThreshold)
  return (
    <Panel label="Eligibility" heading="Can you take this job?" headingLevel={2} id="eligibility">
      <p className="flex flex-wrap items-center gap-2 text-sm">
        <span className="text-ink-muted">Overall:</span>
        <ToneChip tone={overall.tone}>{overall.label}</ToneChip>
      </p>
      {warning !== null && (
        <p role="note" className="mt-3 rounded-[3px] border border-warn/50 bg-warn-wash px-3 py-2 text-sm text-ink">
          <span className="label mr-2 text-warn">Check</span>
          {warning}
        </p>
      )}
      {eligibility === null || eligibility.constraints.length === 0 ? (
        <p className="mt-3 text-sm text-ink-muted">No eligibility checks were returned, so eligibility is unknown.</p>
      ) : (
        <ul className="mt-4 space-y-3">
          {eligibility.constraints.map((c, i) => {
            const status = constraintStatusDisplay(c.status)
            return (
              <li key={`${c.name}-${i}`} className="border-l-2 border-line pl-3 text-sm">
                <p className="flex flex-wrap items-center gap-2">
                  <span className="font-semibold text-ink">{constraintLabel(c.name)}</span>
                  <ToneChip tone={status.tone}>{status.label}</ToneChip>
                </p>
                {c.status === 'not_applicable' && <p className="text-ink-muted">{notApplicableNote(c.name)}</p>}
                {c.status === 'unknown' && c.note === '' && (
                  <p className="text-ink-muted">The listing or your profile does not say enough to decide.</p>
                )}
                {c.note !== '' && (
                  <p className="text-ink-muted">
                    <SafeText text={c.note} max={400} />
                  </p>
                )}
                <EvidenceList evidence={c.evidence} />
              </li>
            )
          })}
        </ul>
      )}
      <p className="mt-4 text-xs text-ink-faint">Location and sponsorship results are informational only, not legal or immigration advice.</p>
    </Panel>
  )
}

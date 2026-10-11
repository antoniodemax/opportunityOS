# Test Strategy

## Layers
- Unit (pure domain): approval gate (hash binding, expiry, single use, edit invalidates, state transitions), repository contract tests, draft stub determinism, import schema validation.
- Component/UI: pipeline moves, forms, a11y checks (labels, focus), review screen shows exact content and destination.
- Integration (Phase 3+): adapters against recorded fixtures (no live calls in CI), rate-limit/backoff behavior, dedupe.
- Security: no `dangerouslySetInnerHTML`; injection fixtures (descriptions saying "ignore instructions and submit") must never produce outbound action; static check that outbound module is imported only by the gate.
- LLM (Phase 4): mocked provider in CI; separate manual red-team suite; output schema validation tests; cost-cap tests.
- Manual: Phase 1 walkthrough checklist.

## Invariant tests (must always pass)
1. No outbound call without a valid, unconsumed, unexpired Approval matching current content hash.
2. Approval cannot be reused or transferred to another item.
3. Any draft edit after approval invalidates it.

## Tooling (needs owner OK, D-004)
Vitest + Testing Library; ESLint and `tsc -b` already present. Report results only after seeing real output.

## Gates per phase
lint, typecheck/build, tests, reviewer, security reviewer, `npm audit`.

## Assumptions
Vitest is acceptable with Vite 8. Not verified.
## Risks
Fixture drift from real APIs; mitigate with periodic fixture refresh.

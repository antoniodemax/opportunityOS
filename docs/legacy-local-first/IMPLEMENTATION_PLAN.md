# Implementation Plan

Each phase: small, ends with tests run, reviewer (+ security for sensitive code), docs updated (workflow rules).

## Phase 1: Local-first tracker (small, shippable)
Scope
1. Domain types + `Repository` interface + IndexedDB (or localStorage fallback) implementation.
2. Profile page (edit, paste CV text; file upload deferred).
3. Opportunities: manual add/edit/delete, pipeline board/list, deadline sorting.
4. Draft stub: `DraftProvider` template fill from profile + opportunity, versioned drafts, edit in place.
5. Approval gate model: Approval/AuditEvent types, hash binding, expiry, single-use, with unit tests. UI shows review screen and "Approve" then "Mark as submitted (I submitted it myself)". No outbound code.
6. JSON export/import; "delete all data".
7. Rendering safety: opportunity text rendered as plain text (no `dangerouslySetInnerHTML`).
Out of scope: network calls, accounts, LLM, discovery.
Exit criteria: lint + typecheck + build + unit tests pass (output seen); a test proves edit-after-approval invalidates approval and approvals are single-use; manual walk-through of add -> draft -> approve -> mark submitted.
New dependencies: none required except a test runner (Vitest, needs owner OK) and optionally an IndexedDB helper.

## Phase 2: Usability
Reminders/deadline views, CV file import (parse locally), templates per kind (job/gig/grant), PDF/text export of drafts, accessibility pass.

## Phase 3: Backend + discovery (needs owner decisions D-005, D-006)
Pick backend, add auth, migrate Repository, add first adapters (Remotive, ReliefWeb after appname approval, Greenhouse public boards for chosen companies), scheduled fetch within source limits, dedupe, attribution display.

## Phase 4: LLM drafting and matching (needs spend authorization)
Server-side proxy, untrusted-content handling, schema-validated outputs, cost cap and usage log, red-team tests for injection.

## Phase 5: Optional
Email-draft creation (never send), calendar reminders, additional sources, data-protection registration review if usage expands beyond personal.

## Assumptions
- Owner has time for small phases; Phase 1 about a few focused sessions.
## Risks
- Pulling in LLM/backend too early; keep Phase 1 offline.
- Test runner choice unapproved: ask owner (D-004).

# Architecture

## Principles
Local-first, free-tier, least privilege, untrusted-content isolation, approval gate as a core domain concept (not UI polish).

## Phase 1 (no backend)
- React 19 + TS + Vite + Tailwind 4 (existing).
- Storage: browser IndexedDB behind a `Repository` interface (so a server store can replace it later). No localStorage fallback (see IMPLEMENTATION_PLAN 1b for the behavior when IndexedDB is unavailable). Library choice (raw IndexedDB wrapper, `idb`, Dexie) is open; adding packages needs owner go-ahead and `npm audit`. A thin hand-written wrapper is the default.
- Export/import JSON for backup (browser storage can be cleared). Import is untrusted input (SECURITY_PLAN).
- Draft body is written by the owner. No draft generator in Phase 1 unless justified in IMPLEMENTATION_PLAN. No network.
- No secrets, no API keys in the client.

## Domain model (sketch)
- Profile: identity, links, skills, experience, education, projects, CV text (paste-only in Phase 1; no file refs).
- Opportunity: id, kind (job|gig|grant), title, org, url, source (manual|adapter name), deadline, description (untrusted text), status (see Pipeline states), notes, createdAt.
- Draft: id, opportunityId, version, body, attachments (CV version id(s); empty in Phase 1 unless a CV snapshot is attached), destination (URL or email address the owner intends to submit to), actionType (e.g. `apply-web`, `send-email`), generatedBy (owner|stub|model id), contentHash (derived, see below).
- Approval: id, draftId, draftVersion, contentHash, schemaVersion, actionType, destination, approvedAt, expiresAt, consumedAt|null, revokedAt|null.
- AuditEvent: append-only, hash-chained (see Audit log).

## Pipeline states (single list, shared with PRD)
Saved, Interested, Drafting, ReadyForReview, Approved, Submitted, Interview, Outcome, Archived.
- Owner-editable states: Saved, Interested, Drafting, ReadyForReview, Interview, Outcome, Archived. The generic "change status" action and the generic repository `update` can set only these.
- Approved and Submitted are **derived** and reachable only through gate functions (`approve`, `markSubmitted`). They are never set by a generic status edit, by import, or by the repository directly. Import strips them (SECURITY_PLAN).
  - Approved = a live approval exists for the current draft hash (unconsumed, unexpired, unrevoked).
  - Submitted = an approval for this draft was consumed by `markSubmitted`.
- Interview/Outcome can only follow Submitted (or be set by the owner on an opportunity that was submitted outside the app; the audit log records that no approval backs it).

## Approval gate (design)
Gate scope: the gate guards the owner's *own* manual submission record. In Phase 1 there is no outbound function; "Submitted" is the owner's manual self-attestation ("I submitted this myself"), bound to a consumed approval. It is not an outbound action.

**Security posture (stated plainly).** In Phase 1 the gate is a UX and integrity guard, NOT a security boundary. It is client-only: any script running in the origin (e.g. via XSS or a malicious dependency) can write forged Approval rows to IndexedDB or call the gate functions. A real boundary needs a server-side approval ledger and server-held outbound credentials (the browser never holds credentials that can send), planned for Phase 3-4. Until then, the protection against unintended submission is that no outbound code exists at all.

### Canonical serialization and hash scope
- Hash input is canonical JSON: UTF-8, object keys sorted lexicographically at every level, no insignificant whitespace, arrays in defined order (attachments sorted by id), strings NFC-normalized, no `undefined`/NaN, numbers as integers only. Includes a `schemaVersion` integer field; any change to the serialization bumps it and old approvals fail verification (they are not migrated).
- Hashed fields: `schemaVersion`, `actionType`, `opportunityId`, `destination`, draft `body`, `attachments` (CV version ids and their own content hashes). Hash = SHA-256 (WebCrypto `crypto.subtle.digest`), hex.
- Any edit to any hashed field (body, attachments/CV version, destination/URL, opportunity id, action type) changes the hash and invalidates the approval. Editing the CV version attached to a draft counts.
- `serialize` and `hash` are pure functions with golden-vector tests (fixed input -> fixed hex).

### Rules
1. Approval requires an explicit user action on a screen showing the exact final content, attachments and the exact destination, rendered as plain text.
2. `approve(draft)` recomputes the hash from the stored draft (never trusts a caller-supplied hash), stores it, and moves the opportunity to derived Approved.
3. One live approval per draft. Creating an approval is idempotent: if a live approval with the same hash exists it is returned; if a live approval with a different hash exists it is superseded (revoked, audited) in the same transaction.
4. Approval expires after a default of **15 minutes** (configurable in settings, bounded 1 to 60 minutes). Expiry is checked at consume time using the clock at that moment.
5. **Consume is atomic.** `markSubmitted(approvalId)` runs in a single IndexedDB readwrite transaction covering approvals, drafts and audit stores: read approval, re-verify hash against the current draft, expiry, not revoked, `consumedAt === null`, then set `consumedAt` (compare-and-set) and append the audit event. Two concurrent consumes (two tabs, double click) result in exactly one success; the loser gets `AlreadyConsumed` and a `denied` audit event. The in-memory repository implements the same CAS semantics so the race test runs in Phase 1a.
6. Single use and non-transferable: an approval is bound to its draft id, version and hash; it cannot be applied to another item.
7. **Expiry and invalidation behavior.** If an approval expires, is revoked, or the draft is edited (hash mismatch), the approval is marked invalid, an audit event is written, and the opportunity returns to **ReadyForReview** (not Drafting). The UI shows a banner on the item: "Your approval expired (15 min). Review the draft again and re-approve." Nothing is submitted or lost. An approval view never silently re-approves.
8. **Revoke:** the owner can revoke a live approval at any time (button on the review screen and in the outstanding-approvals view). Revoked -> ReadyForReview, audited.
9. **Outstanding approvals view:** lists all live approvals (draft, destination, time remaining, hash prefix) with a revoke button, so nothing stays approved unnoticed.
10. Mark as submitted is the owner's manual self-attestation, bound to a consumed approval. It does not send, post or contact anything.
11. Everything else (LLM, adapters, background jobs) has no reference to gate functions that consume approvals or to any outbound function (capability separation). In Phase 3 an outbound function takes an Approval and re-verifies server-side (see Phase 3-4 boundary).
12. Every transition, including denials, is written to the audit log.

### Audit log
- Append-only store; each event has `seq`, `type`, `at`, `opportunityId`, `draftId`, `approvalId`, `contentHash`, `destination`, `prevHash`, `eventHash` where `eventHash = SHA-256(canonical JSON of the event incl. prevHash)`. The chain makes edits and deletions of the middle of the log detectable (`verifyChain` function, tested). It is tamper-evidence, not tamper-proof: a writer with origin access can rebuild the whole chain.
- Event types: approval created, superseded, revoked, expired, invalidated (hash mismatch), denied (consume attempt that failed, with reason), consumed/marked-submitted, import (counts, rejected rows count), delete-all, export.
- No PII payloads: store ids, hashes, destination (a URL or address, which the owner entered) and counts, not body text.
- "Delete all data" also deletes the audit log. This is disclosed to the user in the confirmation dialog ("this also erases the approval history"). An optional last event `delete-all` is not retained after the wipe.
- Export includes the audit log for the owner's records; import never loads audit rows (see SECURITY_PLAN).

## Phase 3+ options (backend)
Figures below are unverified; recheck before deciding.

| Option | Pros | Cons |
|---|---|---|
| Cloudflare Workers + D1 + Pages | Free: Workers 100k req/day, 10 ms CPU; D1 5M reads/100k writes/day, 5 GB; Pages 500 builds/month; no inactivity pause | 10 ms CPU limit on free tight for LLM post-processing; cron limits on free not confirmed; vendor-specific |
| Supabase (Postgres + Auth + RLS) | Free: 500 MB DB, 50k MAU, 1 GB storage; RLS per-user isolation; standard Postgres | Free projects pause after 1 week inactivity; no automatic backups on free; max 2 projects |
| Local-only Node/SQLite server on owner's laptop | Zero cost, data stays local | Not reachable from other devices, no scheduled discovery when laptop off |
Recommendation: stay local through Phase 2; at Phase 3 pick Supabase for Auth+RLS if multi-device is wanted, else Cloudflare Workers+D1 for always-on cron. Decide with owner (DECISIONS D-005).

## Phase 3-4 boundary
A real approval boundary requires: a server-side approval ledger (approvals created and consumed server-side with the same atomic CAS), and outbound credentials (Gmail OAuth, ATS tokens) held only by the server and used only by the function that consumes an approval. The browser never holds a credential that can send. Hosting accounts, OAuth and any credential creation need explicit owner authorization (SECURITY_PLAN).

## LLM integration (Phase 4)
- Calls go through a server-side proxy (key never in the browser). Single user, so one owner-authenticated endpoint.
- Untrusted text (job descriptions) is passed JSON-encoded, labelled as untrusted data, with a system policy; model output is schema-validated; the model has no tools that cause side effects. A cheap classifier screen (Haiku-class) is optional.
- Models: Haiku-class for scoring/screening, Sonnet-class for drafting. See INTEGRATIONS.md for prices.
- Output is a draft only; it enters the approval gate like any other content.

## Discovery pipeline (Phase 3)
Adapter per source -> normalize -> dedupe (URL/hash) -> store as untrusted -> score -> shown in "Suggested". Each adapter declares rate limit, attribution text, and ToS notes. Manual add and URL paste always work.

## Deployment
Phase 1: `npm run dev` locally; optional static hosting on Cloudflare Pages (free) later. Production deploy needs owner authorization (CLAUDE.md hard rule).

## Assumptions
- Single user, one device in Phase 1-2.
- Free-tier limits and prices cited here are as fetched on 2026-10-11, UNVERIFIED, and must be rechecked before any decision.
- Any free-tier account requires no card on file as a precondition (SECURITY_PLAN).

## Risks
- Browser storage loss: mitigated by JSON export reminder.
- Free-tier pause/limits (Supabase pause, Worker CPU): see table.
- Model/price changes: abstract behind `DraftProvider`.

## Sources
- Supabase pricing: https://supabase.com/pricing
- Cloudflare Workers pricing/limits: https://developers.cloudflare.com/workers/platform/pricing/
- Cloudflare Pages limits: https://developers.cloudflare.com/pages/platform/limits/
- Anthropic injection guidance: https://platform.claude.com/docs/en/docs/test-and-evaluate/strengthen-guardrails/mitigate-jailbreaks
- Anthropic pricing: https://platform.claude.com/docs/en/about-claude/pricing

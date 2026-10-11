# Security Plan

## Assets and threats
- Assets: CV/profile (PII), applications, API keys (later), audit log.
- Threats: prompt injection via scraped/pasted opportunity text; XSS from HTML descriptions; key leakage; unintended submission; data loss; supply-chain via npm.

## Controls
1. Approval gate (ARCHITECTURE.md): canonical-hash-bound, atomic single-use, expiring, hash-chained audit. In Phase 1 it is a UX/integrity guard, NOT a security boundary (client-only; XSS could forge rows). The real boundary is Phase 3-4: server-side approval ledger plus server-held outbound credentials.
2. Untrusted content: all opportunity text (including API HTML descriptions, e.g. Remotive returns HTML) is data. Render as text or sanitize with a vetted sanitizer; never inject into system prompts. Real example seen: Remote OK listings embed instructions ("include a specific word and tag") in description text, which shows the injection surface is live.
3. LLM (Phase 4), per Anthropic guidance and OWASP LLM01: untrusted content in tool_result/JSON-encoded form, labelled with source; system policy states it is data; no side-effect tools; least privilege; optional Haiku-class screen; schema-validated outputs; human approval for high-risk actions; red-team tests.
4. Secrets: env vars only, `.env*` gitignored, `.env.example` documents names; API calls only server-side; never log secrets or CV text.
5. Storage: Phase 1 browser storage holds plaintext PII, a recorded deviation from `.claude/rules/security.md` ("encrypt at rest"); see D-010 (Proposed, pending owner acceptance). Backend phase: per-user isolation enforced server-side (RLS or equivalent), encryption at rest provided by host, minimal fields.
6. Web hardening: see "Phase 1 controls" below.
7. Dependencies: pin, `npm audit`, review install scripts, minimal additions.
8. Scraping: only official APIs/feeds or sources whose robots.txt/ToS allow; custom User-Agent; honor rate limits; see INTEGRATIONS.md.
9. Logging: audit events without PII payloads (store ids/hashes).

## Phase 1 controls
1. CSP via `<meta http-equiv="Content-Security-Policy">` in `index.html`: `default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'`. `connect-src 'none'` makes "no network calls" enforceable by the browser. Dev-mode allowances: Vite dev server needs `connect-src ws://localhost:*` (HMR websocket) and may inject inline styles/scripts for React refresh; keep the strict policy for the production build and test it against `vite build` + `vite preview`. A meta tag cannot set `frame-ancestors`; accepted limitation until a real host sets headers.
2. ESLint rule banning `dangerouslySetInnerHTML` (`react/no-danger` or `no-restricted-syntax`); all opportunity/profile text rendered as plain text. Adding an ESLint plugin is a dependency: use `no-restricted-syntax` with the built-in ESLint if no plugin is already installed.
3. URL scheme allowlist: any stored/rendered URL (opportunity url, draft destination) must parse with `new URL()` and have protocol `http:` or `https:` only (reject `javascript:`, `data:`, `file:`); links open with `rel="noopener noreferrer"` and `target="_blank"`.
4. Import is untrusted: hand-rolled validator (no new dependency) with a strict allowlist of fields, size and length limits, and type checks. Import must strip or reject Approval rows, consumed state, derived statuses (Approved/Submitted) and AuditEvent rows; imported opportunities start from owner-editable states only. Import is all-or-nothing with a preview of counts, and writes an audit `import` event.
5. Export warning: the export file is plaintext PII (CV, contacts). The export screen warns the owner before download; owner stores it securely.
6. `navigator.storage.persist()` requested so the browser does not evict data under pressure; failure is surfaced, and export reminders remain.
7. Same-origin sharing: IndexedDB is shared by every page on the same origin (scheme+host+port). Do not host other apps on the same origin, and do not run unrelated dev servers on the same `localhost` port.
8. No console or error-boundary logging of CV text or other PII: error boundaries show a generic message and log only error names/ids.
9. Gate hardening limits: these controls reduce accidental and low-effort abuse only; see control 1 on the real boundary.

## Authorization and account preconditions
- No-card-on-file is a precondition for any free-tier account (hosting, database, LLM). If a provider requires a card, stop and ask the owner.
- Explicit owner authorization is required, per item, before: creating hosting accounts (Cloudflare, Supabase, etc.), connecting Gmail OAuth, creating any API key, and sharing the owner's email address with third parties (ReliefWeb appname registration, Greenhouse or other user-agent contact strings). Contact strings in User-Agent headers publish that address to those services.

## Privacy (Kenya Data Protection Act 2019)
Secondary sources only (statute text and ODPC guidance PDF not read in full): the Act applies to processing personal data of people in Kenya; controllers/processors register with ODPC; breach notice to the Commissioner within 72 hours; data subject rights; cross-border transfer restrictions; fines reported up to KES 5M or 1% turnover (exact figures unverified; recheck against the statute before any decision). ODPC registration page: https://www.odpc.go.ke/ (portal https://dataportal.odpc.go.ke/). For a purely personal tool processing own CV, obligations are likely minimal, but the Act's personal/household exemption was not verified. Referee/third-party contact data and any future multi-user use change this. Recommendation: minimize third-party data, keep data local in Phase 1, send CV to an LLM provider only with owner's informed choice (cross-border transfer), re-check with ODPC (info@odpc.go.ke) before offering to anyone else.

## Phase 4 prompt-injection additions
- Never auto-load remote images (or any remote resource) referenced in untrusted text or model output; this blocks exfiltration via image URLs. CSP `img-src` stays `'self' data:`.
- Links in untrusted text and model output are displayed as text, not clickable, unless the owner copies them; clickable links only pass the URL allowlist.
- The review screen flags claims in a draft that are not traceable to profile facts (e.g. employers, degrees, numbers not present in the Profile) for the owner to confirm or delete.
- A classifier/screen (Haiku-class) is a defense-in-depth signal, not a security control; it can be bypassed. The real controls are no side-effect tools, schema validation and the approval gate.

## Assumptions
- Single trusted user and device in Phase 1.
- Prices, free-tier limits and fines cited anywhere in docs are as read on 2026-10-11 and are UNVERIFIED: recheck before any decision.
- Securiti summary is vendor material and unverified against the statute.

## Risks
- Cross-border transfer to US-hosted LLM/cloud of CV data: owner decision (D-007).
- Plaintext local storage on a shared/lost laptop (D-010).
- Client-only gate can be forged by any script in the origin (XSS/malicious dependency).
- Residual injection risk: mitigated, not eliminated; the approval gate is the backstop.

## Sources
- OWASP LLM01: https://genai.owasp.org/llmrisk/llm01-prompt-injection/
- Anthropic: https://platform.claude.com/docs/en/docs/test-and-evaluate/strengthen-guardrails/mitigate-jailbreaks
- Securiti (secondary, vendor): https://securiti.ai/kenya-data-protection-act-dpa/
- ODPC: https://www.odpc.go.ke/
- Remote OK API (injection-like text observed): https://remoteok.com/api

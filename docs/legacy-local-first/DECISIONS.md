# Decision Log

Status: Proposed (awaiting owner), Accepted (owner has said yes) or Open. This file is the single decision location (ADRs from the domain-modeling skill go in `docs/adr/`). Nothing is Accepted unless the owner answered; the owner has answered no questions yet.

| # | Decision | Status | Rationale |
|---|---|---|---|
| D-001 | Phase 1 is local-first, no backend, no network | Proposed | Smallest shippable; zero cost; no PII leaves device |
| D-002 | Approval gate is a domain primitive: canonical-hash-bound, atomic single-use, expiring (15 min default), hash-chained audit; Phase 1 has no outbound code and the gate is a UX/integrity guard, not a security boundary | Proposed | Hard rule in CLAUDE.md (the rule is the owner's; this design is proposed) |
| D-003 | Discovery only via official APIs/feeds or manual add; no scraping of BrighterMonday; Fuzu only after ToS read | Proposed | robots.txt/ToS findings in INTEGRATIONS.md |
| D-004 | Test runner: Vitest + Testing Library | Proposed | Fits Vite; needs owner OK to install |
| D-005 | Backend at Phase 3: Supabase vs Cloudflare Workers+D1 | Open | Trade-offs in ARCHITECTURE.md |
| D-006 | Request a ReliefWeb appname; pick first adapters (Remotive, ReliefWeb, Greenhouse boards) | Open | Needs owner action (account/email) |
| D-007 | Allow sending CV content to a US-hosted LLM API? | Open | Cross-border data, cost |
| D-008 | LLM models: Haiku-class for scoring, Sonnet-class for drafting | Proposed | Prices in INTEGRATIONS.md |
| D-009 | Untrusted content handled as data (JSON-encoded, labelled), schema-validated outputs, no side-effect tools for LLM | Proposed | Anthropic guidance, OWASP LLM01 |
| D-010 | Phase 1 stores PII (profile, CV text, applications) in plaintext in browser IndexedDB. Explicit deviation from `.claude/rules/security.md` ("encrypt at rest where stored"). Alternative: passphrase-derived WebCrypto key (PBKDF2/Argon-class KDF -> AES-GCM) encrypting records, at the cost of passphrase prompts, lost-passphrase = lost data, and no real protection against XSS in the same origin | Proposed, pending owner acceptance | Single user, own device, simpler recovery; deviation must be accepted knowingly |
| D-011 | Phase 1 split into 1a (pure domain + tests, in-memory repo), 1b (IndexedDB, CRUD), 1c (drafts, approval UI, export/import, CSP); tests use `node:test` with type stripping, no new dependency | Proposed | Smaller reviewable steps; avoids Vitest dependency until approved |
| D-012 | No card on file for any free-tier account; explicit owner authorization before hosting accounts, Gmail OAuth, sharing owner email with ReliefWeb/Greenhouse | Proposed | Hard rule on spending/accounts |
| D-013 | Decision location is this file; ADRs go in `docs/adr/` | Proposed | Removes the `docs/decisions/` ambiguity |

Exact figures (prices, free-tier limits, DPA fines) appearing in decisions or rationale are unverified; recheck before deciding.

## Open questions for the owner
1. Which opportunity types and sources matter most (remote jobs, NGO, local Kenyan, grants)? Any Kenyan grant portals you already use?
2. Single device or multiple devices (decides local vs hosted backend)?
3. Budget: is any LLM spend allowed, and what monthly cap in KES/USD? Until answered, no API use.
4. OK to send your CV to an overseas LLM provider, or keep drafting template-only/local?
5. OK to add Vitest (not needed for Phase 1a, which uses `node:test`) and an IndexedDB helper as dev/runtime dependencies?
6. Willing to request a ReliefWeb appname (needs your email)?
7. Do drafts cover only text, or also tailored CV files?

8. Accept plaintext PII in browser storage for Phase 1 (D-010), or require passphrase encryption?

# PRD: Opportunity OS

Status: draft v0.1 (2026-10-11). Owner: single user (student developer, Kenya).

## Problem
Finding jobs, gigs and grants is scattered across boards and tedious to track. Tailoring each application by hand is slow. The owner wants one personal tool that finds, tracks and drafts, while keeping every submission under the owner's control.

## Goals
1. Single pipeline for opportunities (jobs, gigs, grants) with status, deadlines, notes.
2. Owner profile/CV as the single source of truth for drafting.
3. Tailored drafts (cover letter, answers, CV highlights) generated per opportunity.
4. Discovery from legitimate sources only (official APIs/feeds, manual add).
5. Zero spend until the owner authorizes it.

## Non-goals
- Multi-user SaaS, payments, mobile app (for now).
- Auto-applying, auto-emailing, bulk applying, or scraping sites that disallow it.
- Social/LinkedIn automation.

## Hard requirement: approval gate
Nothing leaves the app (application, email, form post) without a fresh, explicit approval of that specific submission. Approval is per item, bound to the exact content, single-use, and logged. Phase 1 has no outbound capability at all; the owner submits manually and records it. Design in ARCHITECTURE.md section "Approval gate".

## User stories
- Add an opportunity manually (title, org, URL, type, deadline, description paste).
- Move it through a pipeline: Saved, Interested, Drafting, Ready for review, Approved, Submitted (manual record), Interview, Outcome, Archived.
- Maintain a profile (skills, experience, projects, education, links) and upload/paste a CV.
- Generate a draft for an opportunity; edit it; version it.
- See deadlines and what needs action.
- (Later) See suggested opportunities from approved sources with a match score and reasons.
- (Later) Export all my data / delete all my data.

## Success metrics (personal)
- Time to add + draft one application under 10 minutes.
- Zero submissions without a logged approval (invariant, tested).
- Monthly spend: KES 0 until authorized.

## Scope by phase
See IMPLEMENTATION_PLAN.md. Phase 1: local-first tracker + profile + manual add + draft stub + approval gate model.

## Assumptions
- Single user; data fits browser storage in Phase 1.
- Owner prefers free tiers; LLM API usage (paid per token, see INTEGRATIONS.md) needs explicit authorization.
- Owner is a Kenya-based individual processing own data, so DPA obligations are light, but CVs of third parties (referees) count as personal data.

## Risks
- Scope creep into auto-apply: mitigated by hard rule and tests.
- Source ToS changes break integrations: keep adapters isolated, manual add always works.
- Draft quality/hallucinated claims in applications: drafts must only use profile facts; owner reviews.

Sources: see INTEGRATIONS.md, SECURITY_PLAN.md.

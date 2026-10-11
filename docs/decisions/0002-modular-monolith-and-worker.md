# ADR 0002: Modular monolith plus a separate worker

Date: 2026-10-11 · Status: Accepted (review date 2026-10-11; reviewers: independent fresh-context review agents; owner spot-check pending)
Serves: PRD C-1, C-2, C-7, FR-SRC-3, NFR-REL-3, FR-APR-7.

## Context
One developer, one transactional data model, strong need for atomic operations (approval consume, deletion) and for isolating long or risky work (ingestion, parsing, model calls) from request handling.

## Decision
One repository and one backend codebase organized as modules with explicit dependency rules (ARCHITECTURE section 4), deployed as one image with two entrypoints: `api` (FastAPI) and `worker`. A one-shot `migrate` entrypoint runs Alembic. No microservices, Kubernetes, vector database or agent framework.

## Consequences
- Module boundaries are policy enforced by a CI import-boundary check, not by process isolation. Capability separation for the approval gate is additionally enforced by database roles (ADR 0006).
- API and worker scale and fail independently at the process level but share code and schema; deploys are lockstep.
- Splitting a module into a service later is possible because modules interact through `service` interfaces.

## Alternatives rejected
- Microservices: operational cost with no demonstrated need (C-2).
- Worker as threads inside the API process: fails FR-SRC-3.1 and couples failure domains.
- Serverless function per endpoint: poor fit for a long-running worker and connection-pooled Postgres; harder local parity.

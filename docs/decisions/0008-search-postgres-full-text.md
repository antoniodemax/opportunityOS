# ADR 0008: Search approach (Postgres full-text first)

Date: 2026-10-11 · Status: Accepted (review date 2026-10-11; reviewers: independent fresh-context review agents; owner spot-check pending)
Serves: FR-DISC-4, NFR-PERF-2, C-2.

## Context
10k jobs at beta (A-4), filter-heavy queries (arrangement, country, seniority, source, recency) plus keyword search, deterministic pagination, SQL-injection safe, p95 < 500 ms.

## Decision
A stored generated `tsvector` column on `jobs` (title weight A, company B, plain description text C, `simple` configuration to avoid wrong stemming across languages) with a GIN index; `websearch_to_tsquery` for user input; btree/partial indexes for filters; keyset pagination on `(sort_key, id)` with signed opaque cursors. Ranking: `posted_desc` default; relevance `ts_rank` only when `q` is present and requested. Fit sort ranks the filtered set capped at 500 rows in application code (ARCHITECTURE 12). An EXPLAIN-based test asserts index use on seeded 10k rows.

## Consequences
- No new service. Relevance is simpler than a dedicated engine; acceptable for beta.
- Description text duplicates stored text; bounded by source storage rules (`metadata_only` sources have no description to index).
- Trigram or language-specific configs can be added by migration if relevance tests show need. A dedicated search engine or vector search requires measured need and a new ADR.

## Alternatives rejected
External search service and vector database: cost, operations, and C-2.

## Related decision
The Phase 1 source adapter is decided in ADR 0010 (Jobicy, with conditions).

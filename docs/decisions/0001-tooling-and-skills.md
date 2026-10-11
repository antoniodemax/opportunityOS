# ADR 0001: Tooling, skills and agents

Date: 2026-10-11 · Status: Accepted

- Skills in use: mattpocock-skills (tdd, diagnosing-bugs, code-review, to-spec, to-tickets, triage, grilling...), superpowers (brainstorming, planning, verification), frontend-design (UI), claude-api (AI work). Duplicate installs exist (mattpocock-skills from two marketplaces; superpowers synced + official); harmless but may double-list skills. Cleanup deferred; owner may disable extras.
- Conflict rule: where skills prescribe different workflows, follow CLAUDE.md workflow and the safer, more explicit rule. Use one planning process (docs-first) and one review process (code-reviewer agent + security-reviewer), not several overlapping ones.
- Fluent: marketplace `fluent-ke/fluent-plugins` contains only `fluent-ai-skills` (writing/agent-building/design craft skills) and `fluent-3d`. No software-factory plugin was found, so none is used; native subagents + persistent docs are used instead. Re-check if the owner supplies a repo.
- Agents: 11 files in `.claude/agents/`. Claude Code registers project agents at session start; in the creating session they cannot be invoked by name (verified: "Agent type not found"). Workaround: general-purpose agents instructed to read the role file. After restarting Claude Code, invoke by name and verify.

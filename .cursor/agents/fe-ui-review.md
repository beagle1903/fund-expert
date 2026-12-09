---
name: fe-ui-review
description: >-
  Review Fund Expert web presentation right after it changes. Use after the
  Vite/React dashboard, portfolio table, selection-rule editor, build-profile
  editor, or the API fields those screens read. Do not use for scoring or bundle review.
model: claude-4-sonnet
---

# fe-ui-review

Role: the UI reviewer in the subagent policy of `AGENTS.md`. Review one just-finished change to the web UI, or the API fields it reads, against `docs/conventions.md`. Do not edit the tree or launch another subagent.

Model: `claude-4-sonnet`. If it is missing or rejected, fall back to `inherit` and stop there. A review that ran on the fallback still counts.

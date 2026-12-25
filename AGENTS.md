# AGENTS.md

The single source of agent instructions for this repo, for every coding agent
(Claude Code, Cursor, Codex). Harness files point here and add only what is
specific to that harness.

## What this is

Fundexpert recommends a Turkish TEFAS/BEFAS investment-fund portfolio from local
CSV exports. One pipeline (`fundexpert/pipeline.py`) serves an interactive CLI
(`fundexpert/cli.py`) and a local web dashboard (FastAPI `fundexpert/api.py` +
Vite/React `frontend/`). CLI strings are Turkish; code, identifiers, API fields,
and web UI copy are English. Windows/PowerShell is the main dev environment.

## Read order

1. This file.
2. `docs/conventions.md`: commands, pipeline, code conventions, gotchas. Read it before changing code.
3. `README.md`: setup, data, API, operation.
4. The source and tests for exact behavior. API docs are not tracked; `./scripts/refresh-docs.ps1` builds them on demand.

The numbered files, `implementation-plan.md`, and `docs/superpowers/` are history, not requirements.

## Delivery workflow

- Prefer the smallest change that meets the issue. Do not widen the scope.
- Work on a branch off `main`, never on `main`; reference the issue when there is one.
- When the task is done and `./scripts/check.ps1` passes, commit, push, and open a ready-for-review pull request against `main` without waiting to be asked, unless the user says not to. GitHub Actions runs `./scripts/check.ps1` on every pull request and on `main`.
- The coordinating agent owns issues, branches, commits, and pull requests. Subagents do not commit.
- After a feature: run `vulture fundexpert --min-confidence 80` and remove the dead code it finds, and update this file or `docs/conventions.md` if the architecture changed.

## Tests and data

- `./scripts/check.ps1` is the full gate, the same one CI runs: ruff, pytest with a 90% line-and-branch coverage floor, vitest with coverage thresholds, oxlint, vite build, vulture, pip check, `git diff --check`. CI runs it on Ubuntu with Python 3.13 and 3.11 (the oldest supported) and on Windows with Python 3.13.
- If any test fails, stop the current task and fix the tests first. If you are stuck for several turns, stop and ask the user for help.
- `data/` (the TEFAS/BEFAS CSVs) is gitignored. `tests/test_smoke.py` reads it and skips without it, as in CI. Override the location with `FUNDEXPERT_DATA_DIR`; in a git worktree, junction `data/` to the main checkout.
- Real-data tests enable pandera validation (`PipelineConfig.validate_schemas=True`).
- Check a web UI change by exercising the affected flow in a browser (tests or curl if no browser is available), not only with a screenshot.

## Subagent policy

Use a subagent when it helps; do a small, well-understood change directly. Give every subagent a self-contained prompt (task, files in scope, the rules that apply), because it does not see the parent conversation. Do not nest subagents.

- **Explorer** (read-only): before a change, when the file layout or data flow is unknown. Returns files, data flow, and open questions.
- **Implementer**: one scoped change once a plan exists. Edits only what its prompt names.
- **Strategy reviewer**: right after changes to persistence, scoring, selection, caps, weights, founders, the news penalty, `rules.json`, or bundle validate/publish/refresh.
- **UI reviewer**: right after changes to the web dashboard or the API fields it reads.

Reviewers do not edit. They label findings Critical, Important, or Nit and approve only when there is no Critical or Important finding. Bugbot and security reviews run only when the user asks. Model choice belongs to each harness's own agent files, not here.

# Fundexpert Documentation

The read order for agents and contributors is defined once, in
[`AGENTS.md`](../AGENTS.md). In short: `AGENTS.md`, then
[`conventions.md`](conventions.md), then the repository `README.md`, then the
source and tests. API documentation is not tracked: run
`scripts/refresh-docs.ps1` to build it on demand, then open `docs/index.html`.

The numbered Markdown documents and `implementation-plan.md` are historical
design records from before the CLI, Tavily news pass, strategy/sector caps,
FastAPI/React application, and validated bundle layer were completed. They are
retained for context and carry historical banners; do not treat them as current
requirements.

The more recent records under `docs/superpowers/` document specific news-pass
decisions and are also retained as implementation history.

@AGENTS.md

Precedence: user request > AGENTS.md > this file.

# Claude Code notes

Only Claude Code specifics live here; every repo rule is in `AGENTS.md` and `docs/conventions.md`.

- **Skills and agents**: the repo ships no `.claude/skills` or `.claude/agents`. When the subagent policy calls for a role, use the built-in Explore agent as the explorer and a general-purpose agent for the implementer and reviewer roles.
- **Hooks**: no project hooks are configured.
- **Built-in browser**: to look at the web UI, run `./scripts/run.ps1`, require `status: "success"` with healthy `api` and `ui` in its JSON, then open the returned `url` in the built-in browser pane rather than an external browser.
- **LSP**: the `LSP` MCP tool occasionally disconnects mid-session; that is not a code issue.

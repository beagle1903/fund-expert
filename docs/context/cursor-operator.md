# Cursor operator

Cursor follows [`AGENTS.md`](../../AGENTS.md) like every other agent. `.cursor/rules/subagent-routing.mdc` (`alwaysApply: true`) maps the roles in its subagent policy to the `fe-` agents in `.cursor/agents/`, and each agent file pins its own model. The `fe-` prefix keeps them from colliding with Cursor's built-in explore agent.

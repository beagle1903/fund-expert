"""AGENTS.md is the single source of agent instructions; harness files only point to it."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AGENTS_MD = ROOT / "AGENTS.md"
CLAUDE_MD = ROOT / "CLAUDE.md"
CONVENTIONS = ROOT / "docs" / "conventions.md"
CURSOR_AGENTS = ROOT / ".cursor" / "agents"
CURSOR_RULES = ROOT / ".cursor" / "rules"
ROUTING_RULE = CURSOR_RULES / "subagent-routing.mdc"
POINTER_DOCS = (
    ROOT / "docs" / "rules" / "workflow.md",
    ROOT / "docs" / "context" / "cursor-operator.md",
)

ROSTER = {
    "fe-explore": {
        "model": "composer-2.5-fast",
        "readonly": True,
        "cascade": ("composer-2.5-fast", "inherit"),
        "role": "Explorer",
    },
    "fe-implement": {
        "model": "inherit",
        "readonly": False,
        "cascade": ("inherit",),
        "role": "Implementer",
    },
    "fe-strategy-review": {
        "model": "claude-opus-5-thinking-high",
        "readonly": False,
        "cascade": ("claude-opus-5-thinking-high", "inherit"),
        "role": "Strategy reviewer",
    },
    "fe-ui-review": {
        "model": "claude-4-sonnet",
        "readonly": False,
        "cascade": ("claude-4-sonnet", "inherit"),
        "role": "UI reviewer",
    },
}
PINNED_SLUGS = {spec["model"] for spec in ROSTER.values()} - {"inherit"}


def _frontmatter(path: Path) -> dict[str, str]:
    text = path.read_text(encoding="utf-8")
    assert text.startswith("---\n"), path
    body = text.split("---", 2)[1]
    fields: dict[str, str] = {}
    for line in body.splitlines():
        if not line or line[0].isspace() or ":" not in line:
            continue
        key, value = line.split(":", 1)
        fields[key.strip()] = value.strip()
    return fields


def test_agent_files_match_roster():
    names = sorted(path.stem for path in CURSOR_AGENTS.glob("*.md"))
    assert names == sorted(ROSTER)

    for name, expected in ROSTER.items():
        path = CURSOR_AGENTS / f"{name}.md"
        fields = _frontmatter(path)
        assert fields["name"] == name
        assert fields["model"] == expected["model"]
        readonly = fields.get("readonly", "false") == "true"
        assert readonly is expected["readonly"]
        body = path.read_text(encoding="utf-8")
        assert "AGENTS.md" in body
        for slug in expected["cascade"]:
            assert f"`{slug}`" in body


def test_agents_md_holds_the_policy_without_model_slugs():
    text = AGENTS_MD.read_text(encoding="utf-8")
    assert len(text.splitlines()) <= 60
    assert "## Read order" in text
    assert "docs/conventions.md" in text
    assert "smallest change" in text
    for expected in ROSTER.values():
        assert f"**{expected['role']}**" in text
    for slug in PINNED_SLUGS:
        assert slug not in text


def test_claude_md_imports_agents_md_first():
    text = CLAUDE_MD.read_text(encoding="utf-8")
    assert text.startswith("@AGENTS.md")
    assert "user request > AGENTS.md > this file" in text


def test_routing_rule_maps_roles_to_agents():
    text = ROUTING_RULE.read_text(encoding="utf-8")
    assert "alwaysApply: true" in text
    assert "AGENTS.md" in text
    assert "the model that actually ran" in text
    assert "Do not invent another model." in text
    for name, expected in ROSTER.items():
        assert f"| {expected['role']} | `{name}` |" in text
    for slug in PINNED_SLUGS:
        assert slug not in text


def test_scoped_rules_and_docs_point_to_agents_md_without_slugs():
    scoped = [p for p in CURSOR_RULES.glob("*.mdc") if p != ROUTING_RULE]
    assert scoped
    for path in scoped:
        text = path.read_text(encoding="utf-8")
        assert "docs/conventions.md" in text, path
    for path in POINTER_DOCS:
        text = path.read_text(encoding="utf-8")
        assert "AGENTS.md" in text, path
        for slug in PINNED_SLUGS:
            assert slug not in text, path
    assert CONVENTIONS.is_file()

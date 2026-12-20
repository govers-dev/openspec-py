"""Non-interactive project scaffolding and bundled skill install."""

from __future__ import annotations

import shutil
from pathlib import Path

from _openspec.errors import OpenSpecError
from _openspec.graph import package_skills_dir
from _openspec.root import DEFAULT_SCHEMA, serialize_config

TOOL_SKILL_DIRS = {
    "cursor": ".cursor/skills",
    "claude": ".claude/skills",
    "github": ".github/skills",
    "github-copilot": ".github/skills",
    "codex": ".agents/skills",
    "agents": ".agents/skills",
    "grok": ".grok/skills",
    "gemini": ".gemini/skills",
    "opencode": ".opencode/skills",
    "windsurf": ".windsurf/skills",
    "devin": ".devin/skills",
}
COMMON_DETECT = (
    ("cursor", ".cursor"),
    ("claude", ".claude"),
    ("github-copilot", ".github"),
    ("codex", ".agents"),
    ("grok", ".grok"),
)
DEFAULT_TOOLS = ("cursor", "claude", "github-copilot")


def skill_names() -> list[str]:
    root = package_skills_dir()
    return sorted(entry.name for entry in root.iterdir() if entry.is_dir() and (entry / "SKILL.md").is_file())


def copy_skills(destination: Path) -> list[str]:
    source = package_skills_dir()
    destination.mkdir(parents=True, exist_ok=True)
    installed = []
    for name in skill_names():
        target = destination / name
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(source / name, target)
        installed.append(name)
    readme = source / "README.md"
    if readme.is_file():
        shutil.copy2(readme, destination / "README.md")
    return installed


def resolve_tools(tools: str | None, project: Path) -> list[str]:
    if tools is None:
        detected = [tool for tool, marker in COMMON_DETECT if (project / marker).exists()]
        return detected or list(DEFAULT_TOOLS)
    value = tools.strip().lower()
    if value == "none":
        return []
    if value == "all":
        return ["cursor", "claude", "github-copilot", "codex", "grok"]
    selected = []
    unknown = []
    for item in [part.strip() for part in value.split(",") if part.strip()]:
        if item not in TOOL_SKILL_DIRS:
            unknown.append(item)
        elif item not in selected:
            selected.append(item)
    if unknown:
        valid = ", ".join(sorted(set(TOOL_SKILL_DIRS)))
        raise OpenSpecError(
            f"Unknown tool id(s): {', '.join(unknown)}. Use all, none, or: {valid}.",
            "change_error",
        )
    if not selected:
        raise OpenSpecError(
            'The --tools option requires at least one tool ID when not using "all" or "none".',
            "change_error",
        )
    return selected


def init_project(
    target: Path,
    *,
    tools: str | None = None,
    skills_dir: str | None = None,
    language: str | None = None,
) -> dict:
    project = target.resolve()
    project.mkdir(parents=True, exist_ok=True)
    openspec = project / "openspec"
    (openspec / "specs").mkdir(parents=True, exist_ok=True)
    (openspec / "changes" / "archive").mkdir(parents=True, exist_ok=True)
    config_yaml = openspec / "config.yaml"
    config_yml = openspec / "config.yml"
    created_config = False
    if not config_yaml.exists() and not config_yml.exists():
        context = None
        if language:
            context = "\n".join(
                [
                    f"Language: {language}",
                    f"All artifacts must be written in {language}.",
                    "Keep OpenSpec structural headings and SHALL/MUST keywords in English.",
                ]
            )
        config_yaml.write_text(serialize_config(DEFAULT_SCHEMA, context), encoding="utf-8")
        created_config = True

    destinations: list[Path] = []
    selected_tools = resolve_tools(tools, project) if skills_dir is None or tools is not None else []
    if skills_dir:
        destinations.append((project / skills_dir).resolve() if not Path(skills_dir).is_absolute() else Path(skills_dir))
    for tool in selected_tools:
        destinations.append(project / TOOL_SKILL_DIRS[tool])

    installed: dict[str, list[str]] = {}
    seen: set[Path] = set()
    for destination in destinations:
        resolved = destination.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        installed[str(resolved)] = copy_skills(resolved)

    return {
        "path": str(project),
        "openspec": str(openspec),
        "createdConfig": created_config,
        "skills": installed,
        "tools": selected_tools,
    }

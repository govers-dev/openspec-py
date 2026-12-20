"""OpenSpec root resolution and project config."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from _openspec.errors import OpenSpecError

DEFAULT_SCHEMA = "spec-driven"


def find_nearest_root(start: Path | None = None) -> Path | None:
    current = (start or Path.cwd()).resolve()
    if current.is_file():
        current = current.parent
    for candidate in [current, *current.parents]:
        if (candidate / "openspec").is_dir():
            return candidate
    return None


def resolve_root(
    *,
    store: str | None = None,
    allow_implicit: bool = True,
    start: Path | None = None,
) -> dict[str, Any]:
    if store:
        raise OpenSpecError(
            f"Unknown store '{store}'. This Python implementation does not include team stores.",
            "unknown_store",
            target="store",
            fix="Omit --store and use the nearest openspec/ root.",
        )
    nearest = find_nearest_root(start)
    if nearest is not None:
        return _root_payload(nearest, "nearest")
    cwd = (start or Path.cwd()).resolve()
    if allow_implicit:
        return _root_payload(cwd, "implicit")
    raise OpenSpecError(
        "No OpenSpec root found. Run openspec init to set up this project.",
        "no_openspec_root",
        target="openspec.root",
        fix="openspec init",
    )


def _root_payload(path: Path, source: str) -> dict[str, Any]:
    resolved = path.resolve()
    return {
        "path": str(resolved),
        "source": source,
        "changesDir": str(resolved / "openspec" / "changes"),
        "specsDir": str(resolved / "openspec" / "specs"),
        "defaultSchema": read_project_config(resolved).get("schema", DEFAULT_SCHEMA)
        if (resolved / "openspec").is_dir()
        else DEFAULT_SCHEMA,
    }


def to_root_output(root: dict[str, Any]) -> dict[str, Any]:
    payload = {"path": root["path"], "source": root["source"]}
    if root.get("store_id"):
        payload["store_id"] = root["store_id"]
    return payload


def planning_home(root: dict[str, Any]) -> dict[str, Any]:
    return {
        "kind": "repo",
        "root": root["path"],
        "changesDir": root["changesDir"],
        "defaultSchema": root.get("defaultSchema", DEFAULT_SCHEMA),
    }


def config_path(project_root: Path) -> Path | None:
    yaml_path = project_root / "openspec" / "config.yaml"
    yml_path = project_root / "openspec" / "config.yml"
    if yaml_path.is_file():
        return yaml_path
    if yml_path.is_file():
        return yml_path
    return None


def read_project_config(project_root: Path | str) -> dict[str, Any]:
    root = Path(project_root)
    path = config_path(root)
    if path is None:
        return {}
    try:
        parsed = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def read_config_parse_error(project_root: Path | str) -> dict[str, str] | None:
    root = Path(project_root)
    path = config_path(root)
    if path is None:
        return None
    try:
        yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as exc:
        return {"kind": "read", "filePath": str(path), "message": str(exc)}
    except yaml.YAMLError as exc:
        return {"kind": "parse", "filePath": str(path), "message": str(exc)}
    return None


def serialize_config(schema: str = DEFAULT_SCHEMA, context: str | None = None) -> str:
    lines = [f"schema: {schema}", ""]
    if context:
        lines.append("context: |")
        for line in context.split("\n"):
            lines.append(f"  {line}")
        lines.append("")
    else:
        lines.extend(
            [
                "# Project context (optional)",
                "# Add only constraints that should guide OpenSpec artifacts and workflows.",
                "# Include constraints an agent cannot infer by reading the code.",
                "# Keep general project documentation and discoverable codebase facts out.",
                "# Example:",
                "#   context: |",
                "#     Designs and tasks must cover Windows, macOS, and Linux",
                "#     Write all artifacts in Spanish",
                "",
            ]
        )
    lines.extend(
        [
            "# Per-artifact rules (optional)",
            "# Add custom rules for specific artifacts.",
            "# Example:",
            "#   rules:",
            "#     proposal:",
            "#       - Keep proposals under 500 words",
            "#       - Always state what is out of scope",
            "#     tasks:",
            "#       - Break tasks into chunks of max 2 hours",
            "",
            "# Per-operation guidance (optional)",
            "# Add advisory guidance for how apply and archive work should be conducted.",
            "# This is separate from artifact rules above.",
            "# Example:",
            "#   operations:",
            "#     apply:",
            "#       guidance:",
            "#         - Keep test summaries concise",
            "#     archive:",
            "#       guidance:",
            "#         - Summarize the archive outcome before finishing",
            "",
        ]
    )
    return "\n".join(lines)


def inspect_openspec_root(project_root: Path | str) -> dict[str, Any]:
    root = Path(project_root)
    diagnostics: list[dict[str, Any]] = []
    openspec = root / "openspec"
    inspection: dict[str, Any] = {
        "present": openspec.is_dir(),
        "config": {"present": False},
        "specs": {"present": (openspec / "specs").exists()},
        "changes": {"present": (openspec / "changes").exists()},
        "archive": {"present": (openspec / "changes" / "archive").exists()},
        "healthy": False,
        "diagnostics": diagnostics,
    }
    if not openspec.exists():
        diagnostics.append(_health("openspec_root_missing", "Missing openspec/ directory.", "openspec.root"))
        return inspection
    if not openspec.is_dir():
        diagnostics.append(_health("openspec_root_not_directory", "openspec/ exists but is not a directory.", "openspec.root"))
        return inspection
    config = config_path(root)
    if config is not None:
        inspection["config"] = {"present": True, "path": str(config.relative_to(root))}
    else:
        yaml_path = root / "openspec" / "config.yaml"
        yml_path = root / "openspec" / "config.yml"
        if yaml_path.exists() or yml_path.exists():
            diagnostics.append(_health("openspec_config_not_file", "OpenSpec config path exists but is not a file.", "openspec.config"))
        else:
            diagnostics.append(_health("openspec_config_missing", "Missing openspec/config.yaml or openspec/config.yml.", "openspec.config"))
        inspection["config"] = {"present": False}

    for key, relative, code, target in (
        ("specs", "openspec/specs", "openspec_specs_not_directory", "openspec.specs"),
        ("changes", "openspec/changes", "openspec_changes_not_directory", "openspec.changes"),
        ("archive", "openspec/changes/archive", "openspec_archive_not_directory", "openspec.archive"),
    ):
        path = root / relative
        if path.exists() and not path.is_dir():
            diagnostics.append(_health(code, f"{relative} exists but is not a directory.", target))
            inspection[key] = {"present": True}
        else:
            inspection[key] = {"present": path.is_dir()}

    inspection["healthy"] = inspection["present"] and inspection["config"]["present"] and not diagnostics
    return inspection


def _health(code: str, message: str, target: str) -> dict[str, Any]:
    return {"severity": "error", "code": code, "message": message, "target": target}

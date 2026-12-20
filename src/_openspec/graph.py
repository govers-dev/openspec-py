"""Artifact schema loading and dependency graph."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from _openspec.errors import OpenSpecError
from _openspec.root import DEFAULT_SCHEMA

PACKAGE_DATA = Path(__file__).resolve().parent / "data"


def package_schemas_dir() -> Path:
    return PACKAGE_DATA / "schemas"


def package_skills_dir() -> Path:
    return PACKAGE_DATA / "skills"


def user_schemas_dir() -> Path:
    return Path.home() / ".openspec" / "schemas"


def project_schemas_dir(project_root: Path | str) -> Path:
    return Path(project_root) / "openspec" / "schemas"


def resolve_schema_dir(name: str, project_root: Path | str | None = None) -> Path:
    schema_name = name.replace(".yaml", "").replace(".yml", "")
    candidates: list[Path] = []
    if project_root:
        candidates.append(project_schemas_dir(project_root) / schema_name)
    candidates.append(user_schemas_dir() / schema_name)
    candidates.append(package_schemas_dir() / schema_name)
    for candidate in candidates:
        if (candidate / "schema.yaml").is_file() or (candidate / "schema.yml").is_file():
            return candidate
    raise OpenSpecError(f"Schema '{name}' not found", "change_error")


def schema_source(schema_dir: Path, project_root: Path | str | None = None) -> str:
    resolved = schema_dir.resolve()
    if project_root:
        project = project_schemas_dir(project_root).resolve()
        try:
            resolved.relative_to(project)
            return "project"
        except ValueError:
            pass
    try:
        resolved.relative_to(user_schemas_dir().resolve())
        return "user"
    except ValueError:
        return "package"


def load_schema_from_dir(schema_dir: Path) -> dict[str, Any]:
    for filename in ("schema.yaml", "schema.yml"):
        path = schema_dir / filename
        if path.is_file():
            return parse_schema(path.read_text(encoding="utf-8"))
    raise OpenSpecError(f"Schema file not found in {schema_dir}", "change_error")


def parse_schema(content: str) -> dict[str, Any]:
    parsed = yaml.safe_load(content)
    if not isinstance(parsed, dict):
        raise OpenSpecError("Invalid schema: expected a mapping", "change_error")
    if not parsed.get("name"):
        raise OpenSpecError("Invalid schema: name is required", "change_error")
    artifacts = parsed.get("artifacts")
    if not isinstance(artifacts, list) or not artifacts:
        raise OpenSpecError("Invalid schema: at least one artifact required", "change_error")
    ids: list[str] = []
    for artifact in artifacts:
        if not isinstance(artifact, dict) or not artifact.get("id"):
            raise OpenSpecError("Invalid schema: artifact ID is required", "change_error")
        artifact.setdefault("requires", [])
        artifact.setdefault("description", "")
        artifact.setdefault("template", f"{artifact['id']}.md")
        artifact.setdefault("generates", f"{artifact['id']}.md")
        ids.append(artifact["id"])
    if len(ids) != len(set(ids)):
        raise OpenSpecError("Duplicate artifact ID", "change_error")
    valid = set(ids)
    for artifact in artifacts:
        for req in artifact.get("requires") or []:
            if req not in valid:
                raise OpenSpecError(
                    f"Invalid dependency reference in artifact '{artifact['id']}': '{req}' does not exist",
                    "change_error",
                )
    apply = parsed.get("apply")
    if isinstance(apply, dict):
        for req in apply.get("requires") or []:
            if req not in valid:
                raise OpenSpecError(
                    f"Invalid apply.requires reference: '{req}' does not exist (artifacts: {', '.join(ids)})",
                    "change_error",
                )
    _validate_no_cycles(artifacts)
    return parsed


def _validate_no_cycles(artifacts: list[dict[str, Any]]) -> None:
    graph = {artifact["id"]: list(artifact.get("requires") or []) for artifact in artifacts}
    visiting: set[str] = set()
    visited: set[str] = set()

    def dfs(node: str, stack: list[str]) -> None:
        visiting.add(node)
        stack.append(node)
        for dep in graph.get(node, []):
            if dep in visiting:
                cycle = stack[stack.index(dep) :] + [dep]
                raise OpenSpecError(f"Cyclic dependency detected: {' → '.join(cycle)}", "change_error")
            if dep not in visited:
                dfs(dep, stack)
        stack.pop()
        visiting.remove(node)
        visited.add(node)

    for artifact_id in graph:
        if artifact_id not in visited:
            dfs(artifact_id, [])


class ArtifactGraph:
    def __init__(self, schema: dict[str, Any]) -> None:
        self.schema = schema
        self.artifacts = {artifact["id"]: artifact for artifact in schema["artifacts"]}
        self.declaration_order = {artifact["id"]: index for index, artifact in enumerate(schema["artifacts"])}

    def get_artifact(self, artifact_id: str) -> dict[str, Any] | None:
        return self.artifacts.get(artifact_id)

    def get_all_artifacts(self) -> list[dict[str, Any]]:
        return list(self.schema["artifacts"])

    def compare(self, a: str, b: str) -> int:
        return self.declaration_order.get(a, 10**9) - self.declaration_order.get(b, 10**9)

    def get_build_order(self) -> list[str]:
        in_degree = {artifact_id: len(artifact.get("requires") or []) for artifact_id, artifact in self.artifacts.items()}
        dependents = {artifact_id: [] for artifact_id in self.artifacts}
        for artifact in self.artifacts.values():
            for req in artifact.get("requires") or []:
                dependents[req].append(artifact["id"])
        queue = sorted([artifact_id for artifact_id, degree in in_degree.items() if degree == 0], key=lambda item: self.declaration_order[item])
        result: list[str] = []
        while queue:
            current = queue.pop(0)
            result.append(current)
            newly_ready = []
            for dep in dependents[current]:
                in_degree[dep] -= 1
                if in_degree[dep] == 0:
                    newly_ready.append(dep)
            queue.extend(newly_ready)
            queue.sort(key=lambda item: self.declaration_order[item])
        return result

    def get_next_artifacts(self, completed: set[str]) -> list[str]:
        ready = []
        for artifact in self.artifacts.values():
            if artifact["id"] in completed:
                continue
            if all(req in completed for req in artifact.get("requires") or []):
                ready.append(artifact["id"])
        return sorted(ready, key=lambda item: self.declaration_order[item])

    def is_complete(self, completed: set[str]) -> bool:
        return all(artifact_id in completed for artifact_id in self.artifacts)

    def get_blocked(self, completed: set[str]) -> dict[str, list[str]]:
        blocked: dict[str, list[str]] = {}
        for artifact in self.artifacts.values():
            if artifact["id"] in completed:
                continue
            unmet = [req for req in artifact.get("requires") or [] if req not in completed]
            if unmet:
                blocked[artifact["id"]] = sorted(unmet, key=lambda item: self.declaration_order[item])
        return blocked


def is_glob_pattern(pattern: str) -> bool:
    return any(token in pattern for token in ("*", "?", "[")) or ("{" in pattern and "}" in pattern)


def is_specs_artifact_path(generates: str) -> bool:
    normalized = generates.replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    return normalized.startswith("specs/")


def resolve_artifact_outputs(change_dir: Path, generates: str) -> list[str]:
    change_dir = change_dir.resolve()
    if not is_glob_pattern(generates):
        path = (change_dir / generates).resolve()
        try:
            path.relative_to(change_dir)
        except ValueError as exc:
            raise OpenSpecError(f"Path is outside the allowed directory: {path}", "change_error") from exc
        return [str(path)] if path.is_file() else []
    matches = []
    for match in change_dir.glob(generates):
        if match.is_file():
            resolved = match.resolve()
            try:
                resolved.relative_to(change_dir)
            except ValueError:
                continue
            matches.append(str(resolved))
    return sorted(set(matches))


def resolve_artifact_output_path(change_dir: Path, generates: str) -> str:
    return str((change_dir / generates).resolve())


def list_schemas_with_info(project_root: Path | str | None = None) -> list[dict[str, Any]]:
    schemas: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add_from(directory: Path, source: str) -> None:
        if not directory.is_dir():
            return
        for entry in sorted(directory.iterdir(), key=lambda item: item.name):
            if not entry.is_dir() or entry.name in seen:
                continue
            schema_file = entry / "schema.yaml"
            if not schema_file.is_file():
                schema_file = entry / "schema.yml"
            if not schema_file.is_file():
                continue
            try:
                schema = parse_schema(schema_file.read_text(encoding="utf-8"))
            except Exception:
                continue
            schemas.append(
                {
                    "name": entry.name,
                    "description": schema.get("description") or "",
                    "artifacts": [artifact["id"] for artifact in schema["artifacts"]],
                    "source": source,
                }
            )
            seen.add(entry.name)

    if project_root:
        add_from(project_schemas_dir(project_root), "project")
    add_from(user_schemas_dir(), "user")
    add_from(package_schemas_dir(), "package")
    return schemas


def resolve_change_schema(change_dir: Path, override: str | None, project_root: Path | str) -> tuple[str, Path]:
    from _openspec.metadata import read_change_metadata
    from _openspec.root import read_project_config

    if override:
        return override, resolve_schema_dir(override, project_root)
    metadata = None
    try:
        metadata = read_change_metadata(change_dir)
    except Exception:
        metadata = None
    if metadata and metadata.get("schema"):
        name = str(metadata["schema"])
        return name, resolve_schema_dir(name, project_root)
    config = read_project_config(project_root)
    name = str(config.get("schema") or DEFAULT_SCHEMA)
    return name, resolve_schema_dir(name, project_root)

"""Status, instructions, and change scaffolding."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from _openspec.errors import OpenSpecError
from _openspec.graph import (
    ArtifactGraph,
    is_specs_artifact_path,
    load_schema_from_dir,
    resolve_artifact_output_path,
    resolve_artifact_outputs,
    resolve_change_schema,
    resolve_schema_dir,
)
from _openspec.metadata import (
    read_change_metadata,
    read_skip_specs_marker,
    read_unknown_change_metadata_keys,
    format_unknown_change_metadata_keys_message,
    today,
    validate_change_name,
    write_change_metadata,
)
from _openspec.root import DEFAULT_SCHEMA, planning_home, read_project_config
from _openspec.tasks import parse_located_task_lines

SKIP_SPECS_INSTRUCTIONS_WARNING = (
    "This change declares skip_specs: true in .openspec.yaml (no spec-level behavior changes), so this artifact is skipped.\n"
    "Do not create spec files - they will conflict with that marker. If requirements now change, remove skip_specs from .openspec.yaml and rerun this command."
)


def lookup_change_name_problem(change_name: str) -> str | None:
    if change_name in {".", ".."}:
        return "Change name cannot be a relative path segment"
    if "/" in change_name or "\\" in change_name:
        return "Change name cannot contain path separators"
    if "\0" in change_name:
        return "Change name cannot contain null characters"
    if change_name.startswith("."):
        return "Change name cannot start with a dot"
    if change_name == "archive":
        return "'archive' is reserved for archived changes"
    return None


def available_changes(changes_dir: Path) -> list[str]:
    if not changes_dir.is_dir():
        return []
    return sorted(
        entry.name
        for entry in changes_dir.iterdir()
        if entry.is_dir() and entry.name != "archive" and not entry.name.startswith(".")
    )


def validate_change_exists(change_name: str | None, root: dict[str, Any]) -> str:
    changes_dir = Path(root["changesDir"])
    available = available_changes(changes_dir)
    hint = "openspec new change <name>"
    if not change_name:
        if not available:
            raise OpenSpecError(f"No changes found. Create one with: {hint}", "change_error")
        raise OpenSpecError(
            "Missing required option --change. Available changes:\n  " + "\n  ".join(available),
            "change_error",
        )
    problem = lookup_change_name_problem(change_name)
    if problem:
        raise OpenSpecError(f"Invalid change name '{change_name}': {problem}", "change_error")
    change_path = changes_dir / change_name
    if not change_path.is_dir():
        if not available:
            raise OpenSpecError(
                f"Change '{change_name}' not found. No changes exist. Create one with: {hint}",
                "change_error",
            )
        raise OpenSpecError(
            f"Change '{change_name}' not found. Available changes:\n  " + "\n  ".join(available),
            "change_error",
        )
    return change_name


def load_change_context(root: dict[str, Any], change_name: str, schema_override: str | None = None) -> dict[str, Any]:
    change_dir = Path(root["changesDir"]) / change_name
    project_root = Path(root["path"])
    schema_name, schema_dir = resolve_change_schema(change_dir, schema_override, project_root)
    schema = load_schema_from_dir(schema_dir)
    graph = ArtifactGraph(schema)
    completed = {
        artifact["id"]
        for artifact in graph.get_all_artifacts()
        if resolve_artifact_outputs(change_dir, artifact["generates"])
    }
    skipped: set[str] = set()
    marker = read_skip_specs_marker(change_dir)
    metadata = None
    try:
        metadata = read_change_metadata(change_dir)
    except Exception:
        metadata = None
    if marker.get("declared"):
        for artifact in graph.get_all_artifacts():
            if is_specs_artifact_path(artifact["generates"]) and artifact["id"] not in completed:
                completed.add(artifact["id"])
                skipped.add(artifact["id"])
    warnings = []
    unknown = read_unknown_change_metadata_keys(change_dir)
    if unknown:
        warnings.append(format_unknown_change_metadata_keys_message(unknown))
    return {
        "graph": graph,
        "schema": schema,
        "schemaName": schema_name,
        "schemaDir": schema_dir,
        "changeName": change_name,
        "changeDir": change_dir,
        "projectRoot": project_root,
        "completed": completed,
        "skipped": skipped,
        "metadata": metadata,
        "warnings": warnings,
        "planningHome": planning_home(root),
    }


def format_change_status(context: dict[str, Any]) -> dict[str, Any]:
    graph: ArtifactGraph = context["graph"]
    schema = context["schema"]
    apply_requires = (schema.get("apply") or {}).get("requires") or [artifact["id"] for artifact in schema["artifacts"]]
    ready = set(graph.get_next_artifacts(context["completed"]))
    blocked = graph.get_blocked(context["completed"])
    artifact_paths: dict[str, Any] = {}
    statuses = []
    for artifact in graph.get_all_artifacts():
        artifact_paths[artifact["id"]] = {
            "outputPath": artifact["generates"],
            "resolvedOutputPath": resolve_artifact_output_path(context["changeDir"], artifact["generates"]),
            "existingOutputPaths": resolve_artifact_outputs(context["changeDir"], artifact["generates"]),
        }
        if artifact["id"] in context["skipped"]:
            statuses.append(
                {
                    "id": artifact["id"],
                    "outputPath": artifact["generates"],
                    "status": "skipped",
                    "requires": list(artifact.get("requires") or []),
                }
            )
            continue
        if artifact["id"] in context["completed"]:
            statuses.append(
                {
                    "id": artifact["id"],
                    "outputPath": artifact["generates"],
                    "status": "done",
                    "requires": list(artifact.get("requires") or []),
                }
            )
            continue
        if artifact["id"] in ready:
            statuses.append(
                {
                    "id": artifact["id"],
                    "outputPath": artifact["generates"],
                    "status": "ready",
                    "requires": list(artifact.get("requires") or []),
                }
            )
            continue
        statuses.append(
            {
                "id": artifact["id"],
                "outputPath": artifact["generates"],
                "status": "blocked",
                "requires": list(artifact.get("requires") or []),
                "missingDeps": blocked.get(artifact["id"], []),
            }
        )
    order = {artifact_id: index for index, artifact_id in enumerate(graph.get_build_order())}
    statuses.sort(key=lambda item: order.get(item["id"], 0))
    complete = graph.is_complete(context["completed"])
    payload = {
        "changeName": context["changeName"],
        "schemaName": context["schemaName"],
        "planningHome": context["planningHome"],
        "changeRoot": str(context["changeDir"].resolve()),
        "artifactPaths": artifact_paths,
        "nextSteps": build_next_steps(context["changeName"], statuses, complete),
        "actionContext": {
            "mode": "repo-local",
            "sourceOfTruth": "repo",
            "planningArtifacts": [item["id"] for item in statuses],
            "linkedContext": [],
            "allowedEditRoots": [str(context["projectRoot"])],
            "requiresAffectedAreaSelection": False,
            "constraints": ["Repo-local change artifacts and implementation edits are scoped to this project."],
        },
        "isPlanningComplete": complete,
        "isComplete": complete,
        "applyRequires": apply_requires,
        "artifacts": statuses,
    }
    if context["warnings"]:
        payload["warnings"] = context["warnings"]
    return payload


def build_next_steps(change_name: str, statuses: list[dict[str, Any]], complete: bool) -> list[str]:
    ready = next((item for item in statuses if item["status"] == "ready"), None)
    if ready:
        command = f'openspec instructions {ready["id"]} --change "{change_name}" --json'
        return [f"Run {command} before writing that artifact."]
    if complete:
        command = f'openspec instructions apply --change "{change_name}" --json'
        return [f"All planning artifacts are complete. Run {command} to inspect implementation progress."]
    return []


def load_template(schema_dir: Path, template_name: str) -> str:
    path = schema_dir / "templates" / template_name
    if not path.is_file():
        raise OpenSpecError(f"Template not found: {path}", "change_error")
    return path.read_text(encoding="utf-8")


def generate_artifact_instructions(context: dict[str, Any], artifact_id: str) -> dict[str, Any]:
    artifact = context["graph"].get_artifact(artifact_id)
    if not artifact:
        valid = ", ".join(item["id"] for item in context["graph"].get_all_artifacts())
        raise OpenSpecError(
            f"Artifact '{artifact_id}' not found in schema '{context['schemaName']}'. Valid artifacts:\n  {valid}",
            "change_error",
        )
    config = read_project_config(context["projectRoot"])
    dependencies = []
    for dep_id in artifact.get("requires") or []:
        dep = context["graph"].get_artifact(dep_id)
        entry = {
            "id": dep_id,
            "done": dep_id in context["completed"],
            "path": dep["generates"] if dep else dep_id,
            "description": dep.get("description", "") if dep else "",
        }
        if dep_id in context["skipped"]:
            entry["skipped"] = True
        dependencies.append(entry)
    unlocks = [
        item["id"]
        for item in context["graph"].get_all_artifacts()
        if artifact_id in (item.get("requires") or [])
    ]
    payload: dict[str, Any] = {
        "changeName": context["changeName"],
        "artifactId": artifact["id"],
        "schemaName": context["schemaName"],
        "changeDir": str(context["changeDir"].resolve()),
        "planningHome": context["planningHome"],
        "outputPath": artifact["generates"],
        "resolvedOutputPath": resolve_artifact_output_path(context["changeDir"], artifact["generates"]),
        "existingOutputPaths": resolve_artifact_outputs(context["changeDir"], artifact["generates"]),
        "description": artifact.get("description", ""),
        "template": load_template(context["schemaDir"], artifact["template"]),
        "dependencies": dependencies,
        "unlocks": unlocks,
    }
    if artifact.get("instruction"):
        payload["instruction"] = artifact["instruction"]
    if config.get("context"):
        payload["context"] = str(config["context"]).strip()
    rules = (config.get("rules") or {}).get(artifact_id)
    if rules:
        payload["rules"] = rules
    if context["warnings"]:
        payload["warnings"] = context["warnings"]
    if artifact_id in context["skipped"]:
        payload["skipped"] = True
        payload["warning"] = SKIP_SPECS_INSTRUCTIONS_WARNING
    return payload


def _collect_missing_prerequisites(required_ids: list[str], context: dict[str, Any]) -> list[str]:
    needed: set[str] = set()

    def walk(artifact_id: str) -> None:
        if artifact_id in needed or artifact_id in context["completed"]:
            return
        artifact = context["graph"].get_artifact(artifact_id)
        if not artifact:
            return
        for req in artifact.get("requires") or []:
            walk(req)
        if artifact_id not in context["completed"]:
            needed.add(artifact_id)

    for artifact_id in required_ids:
        walk(artifact_id)
    order = context["graph"].get_build_order()
    return [artifact_id for artifact_id in order if artifact_id in needed]


def generate_apply_instructions(context: dict[str, Any]) -> dict[str, Any]:
    schema = context["schema"]
    apply = schema.get("apply") or {}
    required = apply.get("requires") or [artifact["id"] for artifact in schema["artifacts"]]
    tracks = apply.get("tracks")
    missing = []
    for artifact_id in required:
        if artifact_id in context["skipped"]:
            continue
        artifact = context["graph"].get_artifact(artifact_id)
        if artifact and not resolve_artifact_outputs(context["changeDir"], artifact["generates"]):
            missing.append(artifact_id)
    missing_prereqs = _collect_missing_prerequisites(required, context)
    context_files = {}
    for artifact in schema["artifacts"]:
        outputs = resolve_artifact_outputs(context["changeDir"], artifact["generates"])
        if outputs:
            context_files[artifact["id"]] = outputs
    parsed_tasks = []
    tracks_exists = False
    if tracks:
        track_paths = resolve_artifact_outputs(context["changeDir"], tracks)
        tracks_exists = bool(track_paths)
        for path in track_paths:
            parsed_tasks.extend(parse_located_task_lines(Path(path).read_text(encoding="utf-8")))
    tasks = [
        {"id": str(index + 1), "description": task["description"], "done": task["done"]}
        for index, task in enumerate(parsed_tasks)
        if task["description"]
    ]
    total = len(parsed_tasks)
    complete = sum(1 for task in parsed_tasks if task["done"])
    remaining = total - complete
    if missing:
        state = "blocked"
        chain = ""
        if len(missing_prereqs) > len(missing):
            chain = (
                f"\nNot created yet, in build order: {', '.join(missing_prereqs)}."
                " Build the ones this change needs before applying - the schema says which are conditional."
            )
        instruction = f"Cannot apply this change yet. Missing artifacts: {', '.join(missing)}.{chain}"
    elif tracks and not tracks_exists:
        state = "blocked"
        instruction = f"The {Path(tracks).name} file is missing and must be created."
    elif tracks and tracks_exists and not tasks:
        state = "blocked"
        instruction = f"The {Path(tracks).name} file exists but contains no tasks to work on."
    elif tracks and remaining == 0 and total > 0:
        state = "all_done"
        instruction = "All tracked tasks are complete.\nReview or verify the change as appropriate before archiving."
    else:
        state = "ready"
        instruction = (apply.get("instruction") or "Read context files, work through pending tasks, mark complete as you go.\nPause if you hit blockers or need clarification.").strip()

    payload: dict[str, Any] = {
        "changeName": context["changeName"],
        "changeDir": str(context["changeDir"].resolve()),
        "schemaName": context["schemaName"],
        "contextFiles": context_files,
        "progress": {"total": total, "complete": complete, "remaining": remaining},
        "tasks": tasks,
        "state": state,
        "instruction": instruction,
    }
    if missing:
        payload["missingArtifacts"] = missing
    if missing_prereqs:
        payload["missingPrerequisites"] = missing_prereqs
    warnings = list(context["warnings"])
    if state in {"ready", "all_done"} and not context["skipped"]:
        specs_dir = context["changeDir"] / "specs"
        has_specs = specs_dir.is_dir() and any(specs_dir.rglob("spec.md"))
        marker = read_skip_specs_marker(context["changeDir"])
        if not has_specs and not marker.get("declared"):
            warnings.append(
                "This change is ready to implement but has no delta specs and skip_specs is not set. openspec validate rejects that state."
            )
    if warnings:
        payload["warnings"] = warnings
    config = read_project_config(context["projectRoot"])
    if config.get("context"):
        payload["context"] = str(config["context"]).strip()
    guidance = ((config.get("operations") or {}).get("apply") or {}).get("guidance")
    if guidance:
        payload["operationGuidance"] = guidance
    return payload


def generate_archive_instructions(change_name: str, project_root: Path) -> dict[str, Any]:
    payload: dict[str, Any] = {"changeName": change_name}
    config = read_project_config(project_root)
    if config.get("context"):
        payload["context"] = str(config["context"]).strip()
    guidance = ((config.get("operations") or {}).get("archive") or {}).get("guidance")
    if guidance:
        payload["operationGuidance"] = guidance
    return payload


def generate_create_instructions(project_root: Path) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    config = read_project_config(project_root)
    if config.get("context") and str(config["context"]).strip():
        payload["context"] = str(config["context"]).strip()
    return payload


def create_change(root: dict[str, Any], name: str, schema: str | None = None, goal: str | None = None) -> dict[str, Any]:
    valid, error = validate_change_name(name)
    if not valid:
        raise OpenSpecError(error or "Invalid change name", "change_error")
    project_root = Path(root["path"])
    default_schema = root.get("defaultSchema") or DEFAULT_SCHEMA
    schema_name = schema or default_schema
    resolve_schema_dir(schema_name, project_root)
    schema_obj = load_schema_from_dir(resolve_schema_dir(schema_name, project_root))
    skips_specs = not any(is_specs_artifact_path(artifact["generates"]) for artifact in schema_obj["artifacts"])
    openspec_dir = project_root / "openspec"
    changes_dir = Path(root["changesDir"])
    change_dir = changes_dir / name
    changes_dir.mkdir(parents=True, exist_ok=True)
    if change_dir.exists():
        raise OpenSpecError(f"Change '{name}' already exists at {change_dir}", "change_error")
    change_dir.mkdir()
    (openspec_dir / "specs").mkdir(parents=True, exist_ok=True)
    (openspec_dir / "changes" / "archive").mkdir(parents=True, exist_ok=True)
    config_yaml = openspec_dir / "config.yaml"
    config_yml = openspec_dir / "config.yml"
    if not config_yaml.exists() and not config_yml.exists():
        config_yaml.write_text(f"schema: {default_schema}\n", encoding="utf-8")
    metadata = {"schema": schema_name, "created": today()}
    if skips_specs:
        metadata["skip_specs"] = True
    if goal:
        metadata["goal"] = goal
    write_change_metadata(change_dir, metadata)
    return {
        "id": name,
        "path": str(change_dir.resolve()),
        "metadataPath": str((change_dir / ".openspec.yaml").resolve()),
        "schema": schema_name,
    }

"""CLI command implementations."""

from __future__ import annotations

import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from _openspec.archive_cmd import ArchiveBlocked, archive_change
from _openspec.discovery import (
    describe_nested_change,
    discover_spec_files,
    find_nested_changes,
    find_nested_changes_in,
    list_active_changes,
)
from _openspec.errors import OpenSpecError, diagnostic_from_error
from _openspec.graph import list_schemas_with_info, load_schema_from_dir, resolve_schema_dir, schema_source
from _openspec.init_cmd import init_project
from _openspec.lifecycle import (
    lifecycle_hook_problem,
    list_hooks,
    load_operation_lifecycle,
    read_lifecycle_config,
    resolve_lifecycle_actions,
    to_lifecycle_error,
)
from _openspec.metadata import folder_style_name_problem
from _openspec.parsers import MarkdownParser, parse_change_with_deltas, requirement_to_json
from _openspec.root import (
    inspect_openspec_root,
    read_config_parse_error,
    resolve_root,
    to_root_output,
)
from _openspec.tasks import format_task_status, get_task_progress_for_change
from _openspec.validation import validate_change_delta_specs, validate_spec
from _openspec.workflow import (
    create_change,
    format_change_status,
    generate_apply_instructions,
    generate_archive_instructions,
    generate_artifact_instructions,
    generate_create_instructions,
    load_change_context,
    validate_change_exists,
)
from _openspec import __version__


def emit_json(payload: Any) -> None:
    print(json.dumps(payload, indent=2, ensure_ascii=False))


def fail(error: BaseException, *, json_mode: bool, payload: dict[str, Any] | None, fallback: str) -> int:
    diagnostic = diagnostic_from_error(error, fallback)
    if json_mode:
        emit_json({**(payload or {}), "status": [diagnostic]})
    else:
        print(f"Error: {diagnostic['message']}", file=sys.stderr)
        if diagnostic.get("fix"):
            print(f"Fix: {diagnostic['fix']}", file=sys.stderr)
    return 1


def resolve_command_root(
    options: dict[str, Any],
    *,
    allow_implicit: bool,
    json_mode: bool,
    failure_payload: dict[str, Any] | None,
    fallback: str,
) -> tuple[dict[str, Any] | None, int]:
    try:
        return resolve_root(store=options.get("store"), allow_implicit=allow_implicit), 0
    except OpenSpecError as exc:
        return None, fail(exc, json_mode=json_mode, payload=failure_payload, fallback=fallback)


def cmd_init(args: Any) -> int:
    try:
        result = init_project(
            Path(args.path),
            tools=args.tools,
            skills_dir=args.skills_dir,
            language=args.language,
        )
    except OpenSpecError as exc:
        return fail(exc, json_mode=False, payload=None, fallback="change_error")
    print(f"Initialized OpenSpec at {result['openspec']}")
    if result["createdConfig"]:
        print("Wrote openspec/config.yaml")
    if result["skills"]:
        print("Installed skills:")
        for destination, names in result["skills"].items():
            print(f"  {destination} ({len(names)} skills)")
    else:
        print("Skills: skipped")
    print('Next: openspec new change <name>')
    return 0


def cmd_list(args: Any) -> int:
    json_mode = bool(args.json)
    if args.specs and (args.archived or args.all):
        return fail(
            OpenSpecError("--archived and --all can only be used when listing changes.", "list_error"),
            json_mode=json_mode,
            payload={"specs": [], "root": None} if args.specs else {"changes": [], "root": None},
            fallback="list_error",
        )
    allow_implicit = (Path.cwd() / "openspec" / "project.md").is_file()
    failure = {"specs": [], "root": None} if args.specs else {"changes": [], "root": None}
    root, code = resolve_command_root(
        vars(args), allow_implicit=allow_implicit, json_mode=json_mode, failure_payload=failure, fallback="list_error"
    )
    if root is None:
        return code
    try:
        if args.specs:
            return _list_specs(root, json_mode)
        return _list_changes(root, json_mode, sort=args.sort, archived=args.archived, all_changes=args.all)
    except Exception as exc:
        return fail(exc, json_mode=json_mode, payload=failure, fallback="list_error")


def _list_changes(root: dict[str, Any], json_mode: bool, *, sort: str, archived: bool, all_changes: bool) -> int:
    changes_dir = Path(root["changesDir"])
    archive_dir = changes_dir / "archive"
    include_archived = archived or all_changes
    active = [] if archived and not all_changes else [
        {"name": name, "parent": changes_dir, "archived": False} for name in list_active_changes(changes_dir)
    ]
    archived_dirs = []
    if include_archived and archive_dir.is_dir():
        archived_dirs = [
            {"name": entry.name, "parent": archive_dir, "archived": True}
            for entry in archive_dir.iterdir()
            if entry.is_dir() and not entry.name.startswith(".")
        ]
    change_dirs = [*active, *archived_dirs]
    nested_findings = find_nested_changes(changes_dir, [item["name"] for item in active])
    nested_by_name = {item["name"]: item for item in nested_findings}
    if not change_dirs:
        if json_mode:
            emit_json({"changes": [], "root": to_root_output(root)})
        else:
            print("No archived changes found." if archived and not all_changes else ("No changes found." if all_changes else "No active changes found."))
        return 0

    changes = []
    for item in change_dirs:
        progress = get_task_progress_for_change(item["parent"], item["name"], Path(root["path"]))
        last_modified = _last_modified(item["parent"] / item["name"])
        entry = {
            "name": item["name"],
            "completedTasks": progress["completed"],
            "totalTasks": progress["total"],
            "lastModified": last_modified,
            "archived": item["archived"],
        }
        if not item["archived"] and item["name"] in nested_by_name:
            entry["nested"] = nested_by_name[item["name"]]["nested"]
        changes.append(entry)
    if sort == "name":
        changes.sort(key=lambda item: item["name"])
    else:
        changes.sort(key=lambda item: item["lastModified"], reverse=True)

    if json_mode:
        payload_changes = []
        for change in changes:
            row = {
                "name": change["name"],
                "completedTasks": change["completedTasks"],
                "totalTasks": change["totalTasks"],
                "lastModified": change["lastModified"].astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
                "status": (
                    "no-tasks"
                    if change["totalTasks"] == 0
                    else "complete"
                    if change["completedTasks"] == change["totalTasks"]
                    else "in-progress"
                ),
            }
            if include_archived:
                row["archived"] = change["archived"]
            if change.get("nested"):
                row["nested"] = change["nested"]
            payload_changes.append(row)
        payload: dict[str, Any] = {"changes": payload_changes, "root": to_root_output(root)}
        if nested_findings:
            payload["warnings"] = [
                {
                    "code": "nested_change_directory",
                    "name": finding["name"],
                    "nested": finding["nested"],
                    "message": describe_nested_change(finding),
                }
                for finding in nested_findings
            ]
        emit_json(payload)
        return 0

    groups = [
        ("Changes:", [item for item in changes if not item["archived"]]),
        ("Archived Changes:", [item for item in changes if item["archived"]]),
    ]
    printed = False
    for heading, group in groups:
        if not group:
            continue
        if printed:
            print()
        print(heading)
        width = max(len(item["name"]) for item in group)
        for item in group:
            status = "not a change" if item.get("nested") else format_task_status(
                {"total": item["totalTasks"], "completed": item["completedTasks"]}
            )
            print(f"  {item['name'].ljust(width)}     {status}")
        printed = True
    for finding in nested_findings:
        print()
        print(f"Warning: {describe_nested_change(finding)}")
    return 0


def _list_specs(root: dict[str, Any], json_mode: bool) -> int:
    specs_dir = Path(root["specsDir"])
    discovered = discover_spec_files(specs_dir)
    specs = []
    for item in discovered:
        try:
            spec = MarkdownParser(Path(item["specFile"]).read_text(encoding="utf-8")).parse_spec(item["id"])
            specs.append({"id": item["id"], "requirementCount": len(spec.requirements)})
        except Exception:
            specs.append({"id": item["id"], "requirementCount": 0})
    specs.sort(key=lambda item: item["id"])
    if json_mode:
        emit_json({"specs": specs, "root": to_root_output(root)})
        return 0
    if not specs:
        print("No specs found.")
        return 0
    print("Specs:")
    width = max(len(item["id"]) for item in specs)
    for item in specs:
        print(f"  {item['id'].ljust(width)}     requirements {item['requirementCount']}")
    return 0


def _last_modified(directory: Path) -> datetime:
    latest: datetime | None = None
    for path in directory.rglob("*"):
        try:
            if path.is_file():
                stamp = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
                if latest is None or stamp > latest:
                    latest = stamp
        except OSError:
            continue
    if latest is None:
        return datetime.fromtimestamp(directory.stat().st_mtime, tz=timezone.utc)
    return latest


def cmd_show(args: Any) -> int:
    json_mode = bool(args.json)
    root, code = resolve_command_root(
        vars(args), allow_implicit=True, json_mode=json_mode, failure_payload=None, fallback="show_error"
    )
    if root is None:
        return code
    if not args.item:
        print("Missing required argument <item-name>.", file=sys.stderr)
        return 1
    try:
        return _show_item(root, args)
    except Exception as exc:
        return fail(exc, json_mode=json_mode, payload=None, fallback="show_error")


def _show_item(root: dict[str, Any], args: Any) -> int:
    item = args.item
    type_override = args.type.lower() if args.type else None
    if type_override not in {None, "change", "spec"}:
        type_override = None
    changes = list_active_changes(Path(root["changesDir"]))
    specs = [entry["id"] for entry in discover_spec_files(Path(root["specsDir"]))]
    is_change = item in changes
    is_spec = item in specs
    resolved = type_override or ("change" if is_change else "spec" if is_spec else None)
    if type_override == "change":
        resolved = "change" if is_change else None
    elif type_override == "spec":
        resolved = "spec" if is_spec else None
    if not resolved:
        suggestions = _nearest(item, [*changes, *specs])
        message = f"Unknown item '{item}'. Did you mean: {', '.join(suggestions)}?" if suggestions else f"Unknown item '{item}'."
        if args.json:
            emit_json({"status": [{"severity": "error", "code": "unknown_item", "message": message}]})
        else:
            print(message, file=sys.stderr)
        return 1
    if not type_override and is_change and is_spec:
        message = f"Ambiguous item '{item}' matches both a change and a spec."
        if args.json:
            emit_json(
                {
                    "status": [
                        {
                            "severity": "error",
                            "code": "ambiguous_item",
                            "message": message,
                            "fix": "Pass --type change|spec.",
                        }
                    ]
                }
            )
        else:
            print(message, file=sys.stderr)
            print("Pass --type change|spec.", file=sys.stderr)
        return 1
    if resolved == "change":
        return _show_change(root, item, args)
    return _show_spec(root, item, args)


def _show_change(root: dict[str, Any], name: str, args: Any) -> int:
    problem = folder_style_name_problem(name, "Change name")
    if problem:
        raise OpenSpecError(problem, "show_error")
    change_dir = Path(root["changesDir"]) / name
    nested = find_nested_changes_in(Path(root["changesDir"]), name)
    if nested:
        raise OpenSpecError(describe_nested_change(nested), "show_error")
    proposal = change_dir / "proposal.md"
    if not proposal.is_file():
        raise OpenSpecError(
            f'Change "{name}" has no proposal.md yet. Run "openspec status --change {name}" to see which artifact comes next.',
            "show_error",
        )
    content = proposal.read_text(encoding="utf-8")
    if not args.json:
        print(content, end="" if content.endswith("\n") else "\n")
        return 0
    parsed = parse_change_with_deltas(content, str(change_dir))
    deltas = parsed.get("deltas") or []
    if args.deltas_only or args.requirements_only:
        emit_json({"id": name, "deltas": deltas, "root": to_root_output(root)})
        return 0
    emit_json(
        {
            "id": name,
            "title": _extract_title(content, name),
            "deltaCount": len(deltas),
            "deltas": deltas,
            "root": to_root_output(root),
        }
    )
    return 0


def _show_spec(root: dict[str, Any], spec_id: str, args: Any) -> int:
    for segment in spec_id.split("/"):
        problem = folder_style_name_problem(segment, "Spec id")
        if problem:
            raise OpenSpecError(problem, "show_error")
    spec_path = Path(root["specsDir"]).joinpath(*spec_id.split("/"), "spec.md")
    if not spec_path.is_file():
        raise OpenSpecError(f"Spec '{spec_id}' not found at {spec_path}", "show_error")
    content = spec_path.read_text(encoding="utf-8")
    if not args.json:
        print(content, end="" if content.endswith("\n") else "\n")
        return 0
    if args.requirements and args.requirement:
        raise OpenSpecError("Options --requirements and --requirement cannot be used together", "show_error")
    spec = MarkdownParser(content).parse_spec(spec_id)
    requirements = [requirement_to_json(req) for req in spec.requirements]
    if args.requirement:
        index = int(args.requirement)
        if index < 1 or index > len(requirements):
            raise OpenSpecError(f"Requirement {args.requirement} not found", "show_error")
        requirements = [requirements[index - 1]]
    include_scenarios = not args.no_scenarios and not args.requirements
    if not include_scenarios:
        requirements = [{**req, "scenarios": []} for req in requirements]
    emit_json(
        {
            "id": spec_id,
            "title": spec.name,
            "overview": spec.overview,
            "requirementCount": len(requirements),
            "requirements": requirements,
            "metadata": spec.metadata,
            "root": to_root_output(root),
        }
    )
    return 0


def _extract_title(content: str, change_name: str) -> str:
    match = re.search(r"^#\s+(?:Change:\s+)?(.+)$", content, re.I | re.M)
    title = match.group(1).strip() if match else ""
    return title if title and title.lower() != "proposal" else change_name


def cmd_validate(args: Any) -> int:
    json_mode = bool(args.json)
    bulk = bool(args.all or args.changes or args.specs)
    root, code = resolve_command_root(
        vars(args),
        allow_implicit=not bulk,
        json_mode=json_mode,
        failure_payload=None,
        fallback="validate_error",
    )
    if root is None:
        return code
    config_error = read_config_parse_error(root["path"])
    if config_error:
        unreadable = config_error["kind"] == "read"
        message = (
            f"Could not read {config_error['filePath']} ({config_error['message']})."
            if unreadable
            else f"Could not parse {config_error['filePath']} ({config_error['message']})."
        )
        diagnostic = {
            "severity": "error",
            "code": "unreadable_config" if unreadable else "unparseable_config",
            "message": message,
            "fix": (
                f"Make {config_error['filePath']} a readable file, or remove it."
                if unreadable
                else f"Fix the YAML syntax in {config_error['filePath']}."
            ),
        }
        if json_mode:
            emit_json({"status": [diagnostic]})
        else:
            print(f"Error: {message}", file=sys.stderr)
            print(f"Fix: {diagnostic['fix']}", file=sys.stderr)
        return 1
    try:
        if bulk:
            return _validate_bulk(root, args)
        if not args.item:
            print("Nothing to validate. Try one of:", file=sys.stderr)
            print("  openspec validate --all", file=sys.stderr)
            print("  openspec validate --changes", file=sys.stderr)
            print("  openspec validate --specs", file=sys.stderr)
            print("  openspec validate <item-name>", file=sys.stderr)
            return 1
        return _validate_item(root, args)
    except Exception as exc:
        return fail(exc, json_mode=json_mode, payload=None, fallback="validate_error")


def _validate_item(root: dict[str, Any], args: Any) -> int:
    item = args.item
    type_override = args.type.lower() if args.type else None
    changes = list_active_changes(Path(root["changesDir"]))
    specs = [entry["id"] for entry in discover_spec_files(Path(root["specsDir"]))]
    resolved = type_override if type_override in {"change", "spec"} else ("change" if item in changes else "spec" if item in specs else None)
    if type_override == "change" and item not in changes:
        resolved = None
    if type_override == "spec" and item not in specs:
        resolved = None
    if not resolved:
        suggestions = _nearest(item, [*changes, *specs])
        message = f"Unknown item '{item}'. Did you mean: {', '.join(suggestions)}?" if suggestions else f"Unknown item '{item}'."
        if args.json:
            emit_json({"status": [{"severity": "error", "code": "unknown_item", "message": message}]})
        else:
            print(message, file=sys.stderr)
        return 1
    if not type_override and item in changes and item in specs:
        message = f"Ambiguous item '{item}' matches both a change and a spec."
        if args.json:
            emit_json({"status": [{"severity": "error", "code": "ambiguous_item", "message": message, "fix": "Pass --type change|spec."}]})
        else:
            print(message, file=sys.stderr)
        return 1
    report, duration = _run_validation(root, resolved, item, bool(args.strict))
    _print_validation(resolved, item, report, duration, bool(args.json), root)
    return 0 if report["valid"] else 1


def _validate_bulk(root: dict[str, Any], args: Any) -> int:
    include_changes = bool(args.all or args.changes)
    include_specs = bool(args.all or args.specs)
    results = []
    if include_changes:
        for change_id in sorted(list_active_changes(Path(root["changesDir"]))):
            report, duration = _run_validation(root, "change", change_id, bool(args.strict))
            results.append({"id": change_id, "type": "change", "valid": report["valid"], "issues": report["issues"], "durationMs": duration})
    if include_specs:
        for spec in discover_spec_files(Path(root["specsDir"])):
            report, duration = _run_validation(root, "spec", spec["id"], bool(args.strict))
            results.append({"id": spec["id"], "type": "spec", "valid": report["valid"], "issues": report["issues"], "durationMs": duration})
    passed = sum(1 for item in results if item["valid"])
    failed = len(results) - passed
    by_type: dict[str, Any] = {}
    for kind in ("change", "spec"):
        subset = [item for item in results if item["type"] == kind]
        if subset or (kind == "change" and include_changes) or (kind == "spec" and include_specs):
            by_type[kind] = {
                "items": len(subset),
                "passed": sum(1 for item in subset if item["valid"]),
                "failed": sum(1 for item in subset if not item["valid"]),
            }
    summary = {"totals": {"items": len(results), "passed": passed, "failed": failed}, "byType": by_type}
    if args.json:
        emit_json({"items": results, "summary": summary, "version": "1.0", "root": to_root_output(root)})
    else:
        if not results:
            print("No items found to validate.")
        for item in results:
            mark = "PASS" if item["valid"] else "FAIL"
            print(f"{mark} {item['type']} {item['id']}")
            for issue in item["issues"]:
                print(f"  {issue['level']}: {issue['message']}")
        print(f"{passed} passed, {failed} failed")
    return 1 if failed else 0


def _run_validation(root: dict[str, Any], kind: str, item_id: str, strict: bool) -> tuple[dict[str, Any], int]:
    start = time.time()
    if kind == "change":
        nested = find_nested_changes_in(Path(root["changesDir"]), item_id)
        if nested:
            report = {"valid": False, "issues": [{"level": "ERROR", "path": "file", "message": describe_nested_change(nested)}]}
        else:
            report = validate_change_delta_specs(
                Path(root["changesDir"]) / item_id,
                strict=strict,
                main_specs_dir=Path(root["specsDir"]),
                project_root=Path(root["path"]),
            )
    else:
        report = validate_spec(Path(root["specsDir"]).joinpath(*item_id.split("/"), "spec.md"), strict=strict)
    return report, int((time.time() - start) * 1000)


def _print_validation(kind: str, item_id: str, report: dict[str, Any], duration: int, json_mode: bool, root: dict[str, Any]) -> None:
    if json_mode:
        emit_json(
            {
                "items": [
                    {
                        "id": item_id,
                        "type": kind,
                        "valid": report["valid"],
                        "issues": report["issues"],
                        "durationMs": duration,
                    }
                ],
                "summary": {
                    "totals": {"items": 1, "passed": 1 if report["valid"] else 0, "failed": 0 if report["valid"] else 1},
                    "byType": {kind: {"items": 1, "passed": 1 if report["valid"] else 0, "failed": 0 if report["valid"] else 1}},
                },
                "version": "1.0",
                "root": to_root_output(root),
            }
        )
        return
    print(f"{'PASS' if report['valid'] else 'FAIL'} {kind} {item_id}")
    for issue in report["issues"]:
        print(f"  {issue['level']}: {issue['message']}")


def cmd_status(args: Any) -> int:
    json_mode = bool(args.json)
    if args.all and args.change:
        return fail(
            OpenSpecError("The --all and --change options are mutually exclusive.", "change_error"),
            json_mode=json_mode,
            payload={"changes": [], "root": None} if args.all else None,
            fallback="change_error",
        )
    failure = {"changes": [], "root": None} if args.all else None
    root, code = resolve_command_root(
        vars(args), allow_implicit=True, json_mode=json_mode, failure_payload=failure, fallback="change_error"
    )
    if root is None:
        return code
    try:
        available = list_active_changes(Path(root["changesDir"]))
        if not args.change:
            if args.all and args.schema:
                resolve_schema_dir(args.schema, root["path"])
            if not available:
                if json_mode:
                    emit_json({"changes": [], "message": "No active changes.", "root": to_root_output(root)})
                else:
                    print("No active changes. Create one with: openspec new change <name>")
                return 0
            if args.all:
                entries = []
                nested = {item["name"]: item for item in find_nested_changes(Path(root["changesDir"]), available)}
                failed = False
                for name in sorted(available):
                    if name in nested:
                        entries.append(
                            {
                                "changeName": name,
                                "status": [
                                    {
                                        "severity": "error",
                                        "code": "change_error",
                                        "message": describe_nested_change(nested[name]),
                                    }
                                ],
                            }
                        )
                        failed = True
                        continue
                    try:
                        entries.append(format_change_status(load_change_context(root, name, args.schema)))
                    except Exception as exc:
                        entries.append({"changeName": name, "status": [diagnostic_from_error(exc, "change_error")]})
                        failed = True
                if json_mode:
                    emit_json({"changes": entries, "root": to_root_output(root)})
                else:
                    for index, entry in enumerate(entries):
                        if index:
                            print()
                        if "artifacts" in entry:
                            _print_status(entry)
                        else:
                            print(f"{entry['changeName']}: {entry['status'][0]['message']}")
                return 1 if failed else 0
            raise OpenSpecError(
                "Missing required option --change (or --all for every active change). Available changes:\n  "
                + "\n  ".join(available),
                "change_error",
            )
        change_name = validate_change_exists(args.change, root)
        if args.schema:
            resolve_schema_dir(args.schema, root["path"])
        status = format_change_status(load_change_context(root, change_name, args.schema))
        if json_mode:
            emit_json({**status, "root": to_root_output(root)})
        else:
            _print_status(status)
        return 0
    except Exception as exc:
        return fail(exc, json_mode=json_mode, payload=failure, fallback="change_error")


def _print_status(status: dict[str, Any]) -> None:
    print(f"Change: {status['changeName']}")
    print(f"Schema: {status['schemaName']}")
    for artifact in status["artifacts"]:
        extra = f" (missing: {', '.join(artifact['missingDeps'])})" if artifact.get("missingDeps") else ""
        print(f"  [{artifact['status']}] {artifact['id']} -> {artifact['outputPath']}{extra}")
    for step in status.get("nextSteps") or []:
        print(step)


def cmd_instructions(args: Any) -> int:
    json_mode = bool(args.json)
    artifact = args.artifact
    is_create = artifact == "create" and not args.change
    if is_create:
        root, code = resolve_command_root(
            vars(args),
            allow_implicit=False,
            json_mode=json_mode,
            failure_payload={"root": None},
            fallback="change_error",
        )
        if root is None:
            return code
        try:
            if args.schema:
                resolve_schema_dir(args.schema, root["path"])
            payload = generate_create_instructions(Path(root["path"]))
            payload.update(load_operation_lifecycle(root["path"], "create"))
            if json_mode:
                emit_json({**payload, "root": to_root_output(root)})
            else:
                print("## Create Inputs")
                if payload.get("context"):
                    print(payload["context"])
            return 0
        except Exception as exc:
            return fail(exc, json_mode=json_mode, payload={"root": to_root_output(root)}, fallback="change_error")

    root, code = resolve_command_root(
        vars(args), allow_implicit=True, json_mode=json_mode, failure_payload=None, fallback="change_error"
    )
    if root is None:
        return code
    try:
        change_name = validate_change_exists(args.change, root)
        if args.schema:
            resolve_schema_dir(args.schema, root["path"])
        if artifact == "apply":
            payload = generate_apply_instructions(load_change_context(root, change_name, args.schema))
            payload.update(load_operation_lifecycle(root["path"], "apply"))
        elif artifact == "archive":
            payload = generate_archive_instructions(change_name, Path(root["path"]))
            payload.update(load_operation_lifecycle(root["path"], "archive"))
        else:
            if not artifact:
                context = load_change_context(root, change_name, args.schema)
                valid = [item["id"] for item in context["graph"].get_all_artifacts()]
                raise OpenSpecError(
                    "Missing required argument <artifact>. Valid artifacts:\n  " + "\n  ".join(valid),
                    "change_error",
                )
            payload = generate_artifact_instructions(load_change_context(root, change_name, args.schema), artifact)
        if json_mode:
            emit_json({**payload, "root": to_root_output(root)})
        else:
            _print_instructions(artifact, payload)
        return 0
    except Exception as exc:
        return fail(exc, json_mode=json_mode, payload=None, fallback="change_error")


def _print_instructions(artifact: str | None, payload: dict[str, Any]) -> None:
    if artifact == "apply":
        print(f"## Apply: {payload['changeName']}")
        print(payload["instruction"])
        return
    if artifact == "archive":
        print(f"## Archive Inputs: {payload['changeName']}")
        if payload.get("context"):
            print(payload["context"])
        return
    print(f"## {payload['artifactId']}: {payload['changeName']}")
    print(f"Output: {payload['outputPath']}")
    if payload.get("instruction"):
        print(payload["instruction"])
    print(payload["template"])


def cmd_new_change(args: Any) -> int:
    json_mode = bool(args.json)
    root, code = resolve_command_root(
        vars(args),
        allow_implicit=True,
        json_mode=json_mode,
        failure_payload={"change": None},
        fallback="change_error",
    )
    if root is None:
        return code
    try:
        created = create_change(root, args.name, schema=args.schema, goal=args.goal)
        if args.description:
            Path(created["path"]).joinpath("README.md").write_text(f"# {args.name}\n\n{args.description}\n", encoding="utf-8")
        payload = {"change": created, "root": to_root_output(root)}
        if json_mode:
            emit_json(payload)
        else:
            print(f"Created change '{created['id']}' at {created['path']}/")
            print(f"Schema: {created['schema']}")
            print(f"Next: openspec status --change {created['id']}")
        return 0
    except Exception as exc:
        return fail(exc, json_mode=json_mode, payload={"change": None}, fallback="change_error")


def cmd_archive(args: Any) -> int:
    json_mode = bool(args.json)
    root = None
    try:
        root = resolve_root(store=args.store, allow_implicit=True)
        result = archive_change(
            root,
            args.change,
            {"yes": args.yes, "skip_specs": args.skip_specs, "no_validate": args.no_validate, "json": json_mode},
        )
        if json_mode:
            emit_json({"archive": result, "root": to_root_output(root)})
        return 0
    except Exception as exc:
        diagnostic = diagnostic_from_error(exc, "archive_error")
        if isinstance(exc, ArchiveBlocked):
            diagnostic = exc.diagnostic()
        if json_mode:
            payload: dict[str, Any] = {"archive": None, "status": [diagnostic]}
            if root is not None:
                payload["root"] = to_root_output(root)
            emit_json(payload)
        else:
            print(f"Error: {diagnostic['message']}", file=sys.stderr)
            if diagnostic.get("fix"):
                print(f"Fix: {diagnostic['fix']}", file=sys.stderr)
        return 1


def cmd_schemas(args: Any) -> int:
    json_mode = bool(args.json)
    root, code = resolve_command_root(
        vars(args),
        allow_implicit=True,
        json_mode=json_mode,
        failure_payload={"schemas": [], "root": None},
        fallback="schemas_error",
    )
    if root is None:
        return code
    schemas = list_schemas_with_info(root["path"])
    if json_mode:
        emit_json(schemas)
        return 0
    print("Available schemas:")
    print()
    for schema in schemas:
        source = f" ({schema['source']})" if schema["source"] != "package" else ""
        print(f"  {schema['name']}{source}")
        print(f"    {schema['description']}")
        print(f"    Artifacts: {' → '.join(schema['artifacts'])}")
        print()
    return 0


def cmd_templates(args: Any) -> int:
    try:
        project_root = Path.cwd()
        schema_name = args.schema or "spec-driven"
        schema_dir = resolve_schema_dir(schema_name, project_root)
        schema = load_schema_from_dir(schema_dir)
        source = schema_source(schema_dir, project_root)
        templates = {}
        for artifact in schema["artifacts"]:
            path = (schema_dir / "templates" / artifact["template"]).resolve()
            templates[artifact["id"]] = {"path": str(path), "source": source}
        if args.json:
            emit_json(templates)
        else:
            print(f"Schema: {schema_name}")
            print(f"Source: {source}")
            print()
            for artifact_id, info in templates.items():
                print(f"{artifact_id}:")
                print(f"  {info['path']}")
        return 0
    except Exception as exc:
        return fail(exc, json_mode=bool(args.json), payload=None, fallback="change_error")


def cmd_doctor(args: Any) -> int:
    json_mode = bool(args.json)
    root, code = resolve_command_root(
        vars(args),
        allow_implicit=False,
        json_mode=json_mode,
        failure_payload={"root": None, "store": None, "references": []},
        fallback="doctor_failed",
    )
    if root is None:
        return code
    inspection = inspect_openspec_root(root["path"])
    payload = {
        "root": {
            **to_root_output(root),
            "healthy": inspection["healthy"],
            "status": inspection["diagnostics"],
        },
        "store": None,
        "references": [],
        "status": [],
    }
    if json_mode:
        emit_json(payload)
        return 0
    print("Doctor")
    print()
    print("Root")
    print(f"  Location: {root['path']}")
    print(f"  OpenSpec root: {'ok' if inspection['healthy'] else 'unhealthy'}")
    for diagnostic in inspection["diagnostics"]:
        print(f"  - {diagnostic['message']}")
    print()
    print("References")
    print("  (none declared)")
    return 0


def cmd_context(args: Any) -> int:
    json_mode = bool(args.json)
    root, code = resolve_command_root(
        vars(args),
        allow_implicit=False,
        json_mode=json_mode,
        failure_payload={"root": None, "members": []},
        fallback="context_failed",
    )
    if root is None:
        return code
    payload = {
        "root": {**to_root_output(root), "role": "openspec_root"},
        "members": [],
        "status": [],
    }
    if args.code_workspace:
        output = Path(args.code_workspace).resolve()
        if output.exists() and not args.force:
            return fail(
                OpenSpecError(f"Refusing to overwrite {output}.", "context_file_exists", fix="Pass --force to overwrite, or choose a different path."),
                json_mode=json_mode,
                payload={"root": None, "members": []},
                fallback="context_failed",
            )
        if not output.parent.exists():
            return fail(
                OpenSpecError(f"Output directory does not exist: {output.parent}.", "context_output_dir_missing"),
                json_mode=json_mode,
                payload={"root": None, "members": []},
                fallback="context_failed",
            )
        output.write_text(
            json.dumps({"folders": [{"name": Path(root["path"]).name, "path": root["path"]}]}, indent=2) + "\n",
            encoding="utf-8",
        )
        print(f"Wrote {output}", file=sys.stderr)
    if json_mode:
        emit_json(payload)
        return 0
    print(f"Working context for {Path(root['path']).name} ({root['path']})")
    print()
    print("OpenSpec root")
    print(f"  {Path(root['path']).name}  {root['path']}")
    print()
    print("No references declared; the working set is this root alone.")
    return 0


def cmd_lifecycle_actions(args: Any) -> int:
    json_mode = bool(args.json)
    if args.at is not None:
        problem = lifecycle_hook_problem(args.at)
        if problem:
            diagnostic = {
                "severity": "error",
                "code": "invalid_lifecycle_hook",
                "message": problem,
                "target": "hook",
                "fix": "Pass a built-in hook such as change.apply.before, or a custom hook such as custom.security-review.completed.",
            }
            if json_mode:
                emit_json({"hook": args.at, "status": [diagnostic]})
            else:
                print(f"Error: {problem}", file=sys.stderr)
            return 1
    failure = {"hook": args.at} if args.at is not None else None
    root, code = resolve_command_root(
        vars(args), allow_implicit=True, json_mode=json_mode, failure_payload=failure, fallback="lifecycle_error"
    )
    if root is None:
        return code
    read = read_lifecycle_config(root["path"])
    if read["status"] == "invalid":
        error = to_lifecycle_error(read)
        status = [
            {
                "severity": "error",
                "code": "invalid_lifecycle_config",
                "message": issue,
                "target": "lifecycle",
                "fix": error["fix"],
            }
            for issue in error["issues"]
        ]
        if json_mode:
            emit_json({**(failure or {}), "status": status})
        else:
            for entry in status:
                print(f"Error: {entry['message']}", file=sys.stderr)
        return 1
    config = read["config"] if read["status"] == "ok" else {"actions": {}, "triggers": []}
    if args.at is not None:
        actions = resolve_lifecycle_actions(config, args.at)
        if json_mode:
            emit_json({"hook": args.at, "root": to_root_output(root), "actions": actions})
            return 0
        if not actions:
            print(f"No lifecycle actions are configured for {args.at}.")
            return 0
        print(args.at)
        for index, action in enumerate(actions, start=1):
            print(f"  {index}. {action['id']} ({action['mode']}): {action['title']}")
        return 0
    hooks = list_hooks(config)
    if json_mode:
        emit_json({"root": to_root_output(root), "hooks": hooks})
        return 0
    if not hooks:
        print("No lifecycle actions are configured.")
        print("Add actions and triggers under lifecycle: in openspec/config.yaml to attach agent instructions to workflow hooks.")
        return 0
    print(f"Lifecycle actions ({root['path']})")
    for hook in hooks:
        print()
        print(hook["hook"])
        for index, action in enumerate(hook["actions"], start=1):
            print(f"  {index}. {action['id']} ({action['mode']}): {action['title']}")
    return 0


def cmd_store_list(args: Any) -> int:
    payload = {"stores": [], "status": []}
    if args.json:
        emit_json(payload)
    else:
        print("No stores registered. This Python implementation does not include team stores.")
    return 0


def cmd_view(args: Any) -> int:
    root, code = resolve_command_root(
        vars(args), allow_implicit=True, json_mode=False, failure_payload=None, fallback="change_error"
    )
    if root is None:
        return code
    print("OpenSpec dashboard (text)")
    print()
    _list_changes(root, False, sort="recent", archived=False, all_changes=False)
    print()
    _list_specs(root, False)
    return 0


def cmd_version(args: Any) -> int:
    if args.json:
        emit_json({"schemaVersion": 1, "version": __version__})
    else:
        print(__version__)
    return 0


def _nearest(name: str, candidates: list[str], limit: int = 3) -> list[str]:
    scored = []
    lowered = name.lower()
    for candidate in candidates:
        if lowered in candidate.lower() or candidate.lower() in lowered:
            scored.append(candidate)
    return scored[:limit]

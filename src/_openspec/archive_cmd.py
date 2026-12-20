"""Archive a completed change and merge its delta specs."""

from __future__ import annotations

import re
import shutil
import sys
from datetime import date
from pathlib import Path
from typing import Any

from _openspec.discovery import discover_spec_files, find_nested_changes_in, find_unread_delta_files, has_any_file_under, describe_nested_change
from _openspec.errors import OpenSpecError
from _openspec.merge import build_updated_spec, find_spec_updates, is_retirable_spec
from _openspec.metadata import (
    folder_style_name_problem,
    format_unknown_change_metadata_keys_message,
    read_retire_capabilities_marker,
    read_skip_specs_marker,
    read_unknown_change_metadata_keys,
)
from _openspec.tasks import get_task_progress_for_change
from _openspec.validation import validate_change_delta_specs, validate_spec_content

ARCHIVE_DATE_PREFIX = re.compile(r"^\d{4}-\d{2}-\d{2}-")
DELTA_HEADER = re.compile(r"^##\s+(ADDED|MODIFIED|REMOVED|RENAMED)\s+Requirements", re.I | re.M)


class ArchiveBlocked(OpenSpecError):
    def __init__(self, code: str, message: str, fix: str | None = None) -> None:
        super().__init__(message, code, fix=fix)


def archive_change(root: dict[str, Any], change_name: str | None, options: dict[str, Any]) -> dict[str, Any]:
    json_mode = bool(options.get("json"))
    changes_dir = Path(root["changesDir"])
    archive_dir = changes_dir / "archive"
    specs_dir = Path(root["specsDir"])
    project_root = Path(root["path"])

    if not change_name:
        if json_mode or not sys.stdin.isatty():
            raise ArchiveBlocked(
                "archive_change_name_required",
                "A change name is required: archive --json is non-interactive."
                if json_mode
                else "A change name is required when stdin is not a terminal.",
                "openspec archive <change-name> --yes",
            )
        available = _active_changes(changes_dir)
        if not available:
            raise ArchiveBlocked("archive_change_not_found", "No active changes exist in this root.")
        print("Active changes:")
        for index, name in enumerate(available, start=1):
            print(f"  {index}. {name}")
        choice = input("Select a change to archive: ").strip()
        if choice.isdigit() and 1 <= int(choice) <= len(available):
            change_name = available[int(choice) - 1]
        elif choice in available:
            change_name = choice
        else:
            raise ArchiveBlocked("archive_change_name_required", "No change selected.")

    problem = folder_style_name_problem(change_name, "Change name")
    if problem:
        raise ArchiveBlocked("archive_change_name_invalid", problem)

    change_dir = changes_dir / change_name
    if change_dir.is_symlink():
        raise ArchiveBlocked(
            "archive_change_symlink",
            f"Change '{change_name}' is a symbolic link. Replace it with a real directory before archiving.",
        )
    if not change_dir.is_dir():
        available = _active_changes(changes_dir)
        raise ArchiveBlocked(
            "archive_change_not_found",
            (
                f"Change '{change_name}' not found. Available changes: {', '.join(available)}"
                if available
                else f"Change '{change_name}' not found. No active changes exist in this root."
            ),
        )

    nested = find_nested_changes_in(changes_dir, change_name)
    if nested:
        raise ArchiveBlocked(
            "archive_change_is_namespace_folder",
            f"Cannot archive '{change_name}': {describe_nested_change(nested)}",
            f"Rename openspec/changes/{nested['nested'][0]}/ to a flat change directory, then archive it.",
        )

    unknown = read_unknown_change_metadata_keys(change_dir)
    unknown_warning = format_unknown_change_metadata_keys_message(unknown) if unknown else None
    if unknown_warning and not json_mode:
        print(unknown_warning, file=sys.stderr)

    skip_validation = bool(options.get("no_validate"))
    if not skip_validation:
        if _needs_delta_validation(change_dir):
            report = validate_change_delta_specs(change_dir)
            if not report["valid"]:
                if json_mode:
                    raise ArchiveBlocked(
                        "archive_validation_failed",
                        f"Validation failed for change '{change_name}'.",
                        f"Run openspec validate {change_name} for details, fix the errors, or rerun with --no-validate.",
                    )
                print("Validation failed. Please fix the errors before archiving.")
                for issue in report["issues"]:
                    if issue["level"] == "ERROR":
                        print(f"  {issue['message']}")
                raise ArchiveBlocked("archive_validation_failed", "Validation failed. Please fix the errors before archiving.")
    elif json_mode and not options.get("yes"):
        raise ArchiveBlocked(
            "archive_confirmation_required",
            "Skipping validation requires confirmation: rerun with --yes.",
            "openspec archive <change-name> --json --no-validate --yes",
        )
    elif not json_mode and not options.get("yes"):
        if not sys.stdin.isatty():
            raise ArchiveBlocked(
                "archive_confirmation_required",
                "Skipping validation requires confirmation, and no answer could be read from stdin.",
                "openspec archive <change-name> --no-validate --yes",
            )
        answer = input("WARNING: Skipping validation may archive invalid specs. Continue? (y/N) ").strip().lower()
        if answer not in {"y", "yes"}:
            raise ArchiveBlocked("archive_confirmation_required", "Archive cancelled.")

    progress = get_task_progress_for_change(changes_dir, change_name, project_root)
    incomplete = max(progress["total"] - progress["completed"], 0)
    if incomplete:
        if json_mode:
            if not options.get("yes"):
                raise ArchiveBlocked(
                    "archive_tasks_incomplete",
                    f"{incomplete} incomplete task(s) found for change '{change_name}'.",
                    "Complete the tasks or rerun with --yes.",
                )
        elif not options.get("yes"):
            if not sys.stdin.isatty():
                raise ArchiveBlocked(
                    "archive_tasks_incomplete",
                    f"{incomplete} incomplete task(s) found for change '{change_name}', and no answer could be read from stdin.",
                    "Complete the tasks or rerun with --yes.",
                )
            answer = input(f"Warning: {incomplete} incomplete task(s) found. Continue? ").strip().lower()
            if answer not in {"y", "yes"}:
                raise ArchiveBlocked("archive_tasks_incomplete", "Archive cancelled.")
        elif not json_mode:
            print(f"Warning: {incomplete} incomplete task(s) found. Continuing due to --yes flag.")

    archive_name = change_name if ARCHIVE_DATE_PREFIX.match(change_name) else f"{date.today().isoformat()}-{change_name}"
    archive_path = archive_dir / archive_name
    if archive_path.exists():
        raise ArchiveBlocked("archive_target_exists", f"Archive target already exists: {archive_path}")

    specs_updated = False
    totals = None
    warnings: list[str] = []
    if options.get("skip_specs"):
        if not json_mode:
            print("Skipping spec updates (--skip-specs flag provided).")
    else:
        updates = find_spec_updates(change_dir, specs_dir)
        totals = {"added": 0, "modified": 0, "removed": 0, "renamed": 0}
        retirement_declared = bool(read_retire_capabilities_marker(change_dir).get("declared"))
        prepared = []
        for update in updates:
            try:
                built = build_updated_spec(update, change_name, silent=json_mode)
            except Exception as exc:
                raise ArchiveBlocked("archive_spec_update_failed", str(exc)) from exc
            warnings.extend(built["warnings"])
            outcome = "write"
            if (
                retirement_declared
                and not skip_validation
                and built["noRequirementBlocks"]
                and is_retirable_spec(update["id"], built["rebuilt"])
            ):
                outcome = "retire" if update["exists"] and built["counts"]["removed"] > 0 else ("skip" if not update["exists"] else "write")
            if outcome == "write" and not skip_validation:
                report = validate_spec_content(update["id"], built["rebuilt"])
                if not report["valid"]:
                    errors = [item["message"] for item in report["issues"] if item["level"] == "ERROR"]
                    raise ArchiveBlocked(
                        "archive_spec_validation_failed",
                        f"Updated spec '{update['id']}' failed validation: {'; '.join(errors)}",
                    )
            prepared.append((update, built, outcome))

        for update, built, outcome in prepared:
            for key in totals:
                totals[key] += built["counts"][key]
            target = Path(update["target"])
            if outcome == "skip":
                continue
            if outcome == "retire":
                if target.is_file():
                    target.unlink()
                    specs_updated = True
                    warnings.append(
                        f"{update['id']} - capability retired; deleted the main spec (all requirements removed, declared by retire_capabilities)."
                    )
                _prune_empty(target.parent, specs_dir)
                continue
            existing = target.read_text(encoding="utf-8") if target.is_file() else None
            if existing == built["rebuilt"]:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(built["rebuilt"], encoding="utf-8")
            specs_updated = True
        if not json_mode:
            print(
                f"Totals: + {totals['added']}, ~ {totals['modified']}, - {totals['removed']}, → {totals['renamed']}"
            )
            print("Specs updated successfully." if specs_updated else "Specs already in sync; no files changed.")

    archive_dir.mkdir(parents=True, exist_ok=True)
    shutil.move(str(change_dir), str(archive_path))
    if not json_mode:
        print(f"Change '{change_name}' archived as '{archive_name}'.")

    result: dict[str, Any] = {
        "change": change_name,
        "archivedAs": archive_name,
        "path": str(archive_path.resolve()),
        "specsUpdated": specs_updated,
    }
    if totals is not None:
        result["totals"] = totals
    combined_warnings = [*warnings, *([unknown_warning] if unknown_warning else [])]
    if combined_warnings:
        result["warnings"] = combined_warnings
    return result


def _active_changes(changes_dir: Path) -> list[str]:
    if not changes_dir.is_dir():
        return []
    return sorted(
        entry.name
        for entry in changes_dir.iterdir()
        if entry.is_dir() and entry.name != "archive" and not entry.name.startswith(".")
    )


def _needs_delta_validation(change_dir: Path) -> bool:
    specs_dir = change_dir / "specs"
    if (specs_dir / "spec.md").is_file():
        return True
    if find_unread_delta_files(specs_dir):
        return True
    marker = read_skip_specs_marker(change_dir)
    if marker.get("invalidReason"):
        return True
    if marker.get("declared"):
        try:
            return has_any_file_under(specs_dir)
        except OSError:
            return True
    for spec in discover_spec_files(specs_dir):
        try:
            content = Path(spec["specFile"]).read_text(encoding="utf-8")
        except OSError:
            continue
        if DELTA_HEADER.search(content):
            return True
    return False


def _prune_empty(directory: Path, stop: Path) -> None:
    current = directory
    stop = stop.resolve()
    while current.resolve() != stop and stop in current.resolve().parents:
        try:
            current.rmdir()
        except OSError:
            return
        current = current.parent

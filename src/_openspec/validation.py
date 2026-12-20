"""Spec and change validation matching the upstream OpenSpec validator."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from _openspec.discovery import discover_spec_files, find_unread_delta_files, has_any_file_under
from _openspec.metadata import (
    METADATA_FILENAME,
    format_unknown_change_metadata_keys_message,
    read_skip_specs_marker,
    read_unknown_change_metadata_keys,
)
from _openspec.parsers import (
    MarkdownParser,
    contains_shall_or_must,
    count_empty_scenarios,
    count_scenarios,
    describe_scenario_balance,
    describe_unapplied_content,
    diff_scenario_names,
    extract_requirement_body,
    extract_requirements_section,
    find_main_spec_structure_issues,
    has_scenario_body,
    is_scenario_labeled_header,
    is_unrecognized_delta_section,
    normalize_requirement_name,
    parse_delta_spec,
    parse_scenario_blocks,
    scenario_step_coverage,
    fold_requirement_name,
)

MIN_PURPOSE_LENGTH = 50
MAX_REQUIREMENT_TEXT_LENGTH = 500
MIN_WHY_SECTION_LENGTH = 50
MAX_WHY_SECTION_LENGTH = 1000
MAX_DELTAS_PER_CHANGE = 10
PURPOSE_PLACEHOLDER_PREFIX = "TBD - created by archiving change "
PURPOSE_PLACEHOLDER_SUFFIX = ". Update Purpose after archive."

MESSAGES = {
    "SPEC_PURPOSE_EMPTY": "Purpose section cannot be empty",
    "SPEC_NO_REQUIREMENTS": "Spec must have at least one requirement",
    "CHANGE_WHY_TOO_SHORT": f"Why section must be at least {MIN_WHY_SECTION_LENGTH} characters",
    "CHANGE_WHY_TOO_LONG": f"Why section should not exceed {MAX_WHY_SECTION_LENGTH} characters",
    "CHANGE_NO_DELTAS": "Change must have at least one delta",
    "CHANGE_SKIP_SPECS_CONFLICT": "skip_specs is set in .openspec.yaml but spec files exist under specs/. Remove skip_specs or delete the delta spec files",
    "CHANGE_SKIP_SPECS_ACCEPTED": "skip_specs is set in .openspec.yaml: change declares no spec-level behavior changes, zero deltas accepted",
    "CHANGE_SKIP_SPECS_INVALID_METADATA": "skip_specs is set but .openspec.yaml is not valid change metadata, so the marker is not honored. Fix the metadata",
    "PURPOSE_TOO_BRIEF": f"Purpose section is too brief (less than {MIN_PURPOSE_LENGTH} characters)",
    "PURPOSE_IS_PLACEHOLDER": (
        "Purpose section is still a placeholder rather than a Purpose anyone wrote (the sentence `openspec archive` "
        "writes for a new capability, or a `TBD`/`TODO` marker left in its place). Replace it with what this "
        "capability is for, editing the main spec directly: a `## Purpose` in a delta is read only when the "
        "capability is created, so it cannot replace this one."
    ),
    "REQUIREMENT_TOO_LONG": (
        f"Requirement text is very long (>{MAX_REQUIREMENT_TEXT_LENGTH} characters). Move examples and edge cases into scenarios, or split it into separate requirements that each state one behavior."
    ),
    "REQUIREMENT_NO_SCENARIOS": "Requirement must have at least one scenario",
    "DELTA_DESCRIPTION_TOO_BRIEF": "Delta description is too brief",
    "DELTA_MISSING_REQUIREMENTS": "Delta should include requirements",
    "GUIDE_NO_DELTAS": (
        'No deltas found. Ensure your change has a specs/ directory with capability folders (e.g. specs/http-server/spec.md) containing .md files that use delta headers (## ADDED/MODIFIED/REMOVED/RENAMED Requirements) and that each requirement includes at least one "#### Scenario:" block. If this change intentionally modifies no specs (pure refactor, tooling, docs), set "skip_specs: true" in the change\'s .openspec.yaml instead. Tip: run "openspec change show <change-id> --json --deltas-only" to inspect parsed deltas.'
    ),
    "GUIDE_MISSING_SPEC_SECTIONS": 'Missing required sections. Expected headers: "## Purpose" and "## Requirements".',
    "GUIDE_MISSING_CHANGE_SECTIONS": 'Missing required sections. Expected headers: "## Why" and "## What Changes". Ensure deltas are documented in specs/ using delta headers.',
    "GUIDE_SCENARIO_FORMAT": "Scenarios must use level-4 headers.",
}


def issue(level: str, path: str, message: str, line: int | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {"level": level, "path": path, "message": message}
    if line is not None:
        payload["line"] = line
    return payload


def create_report(issues: list[dict[str, Any]], strict: bool) -> dict[str, Any]:
    errors = sum(1 for item in issues if item["level"] == "ERROR")
    warnings = sum(1 for item in issues if item["level"] == "WARNING")
    info = sum(1 for item in issues if item["level"] == "INFO")
    valid = errors == 0 and (warnings == 0 if strict else True)
    return {"valid": valid, "issues": issues, "summary": {"errors": errors, "warnings": warnings, "info": info}}


def _purpose_placeholder(overview: str) -> bool:
    prose = overview.strip()
    if prose.startswith("TBD") or prose.startswith("TODO"):
        return True
    return PURPOSE_PLACEHOLDER_PREFIX in prose and PURPOSE_PLACEHOLDER_SUFFIX in prose


def _extract_requirement_text(block_raw: str) -> str | None:
    body = extract_requirement_body(block_raw.split("\n")[1:])
    return body or None


def _missing_shall_message(prefix: str, block_name: str, guidance_only: bool = False) -> str:
    base = f"{prefix} {'should' if guidance_only else 'must'} contain SHALL or MUST"
    suffix = " (RFC 2119 best practice for English specs)" if guidance_only else ""
    if contains_shall_or_must(block_name):
        return (
            f"{base} in the requirement body, not only in the header. "
            f'Move the SHALL/MUST statement to the line immediately after the "### Requirement: ..." header.{suffix}'
        )
    return f"{base}{suffix}"


def _scenario_step_issues(block_raw: str, label: str, issue_path: str) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    for scenario in parse_scenario_blocks(block_raw):
        body = "\n".join(scenario.raw.split("\n")[1:])
        if not has_scenario_body(body):
            continue
        if not is_scenario_labeled_header(scenario.raw.split("\n")[0]):
            continue
        has_trigger, has_outcome = scenario_step_coverage(scenario.raw)
        if has_trigger and has_outcome:
            continue
        missing = " and ".join(
            part
            for part, flag in (("a WHEN/GIVEN step", not has_trigger), ("a THEN step", not has_outcome))
            if flag
        )
        issues.append(
            issue(
                "WARNING",
                issue_path,
                f'{label}: scenario "{scenario.name}" is missing {missing}. A scenario needs a trigger and an outcome, e.g. "- **WHEN** an invoice is voided" and "- **THEN** a credit note is issued".',
            )
        )
    return issues


def _empty_scenario_hint(block_raw: str) -> str:
    if count_empty_scenarios(block_raw.split("\n")[1:]) == 0:
        return ""
    return ' (a scenario header with no body under it does not count; add its steps, e.g. "- **WHEN** ..." and "- **THEN** ...")'


def validate_spec_content(spec_name: str, content: str, strict: bool = False) -> dict[str, Any]:
    issues: list[dict[str, Any]] = []
    try:
        spec = MarkdownParser(content).parse_spec(spec_name)
        if not spec.overview:
            issues.append(issue("ERROR", "overview", MESSAGES["SPEC_PURPOSE_EMPTY"]))
        if not spec.requirements:
            issues.append(issue("ERROR", "requirements", MESSAGES["SPEC_NO_REQUIREMENTS"]))
        issues.extend(_apply_spec_rules(spec, content))
    except Exception as exc:
        message = str(exc)
        if "Purpose section" in message or "Requirements section" in message:
            message = f"{message}. {MESSAGES['GUIDE_MISSING_SPEC_SECTIONS']}"
        issues.append(issue("ERROR", "file", message))
    return create_report(issues, strict)


def validate_spec(file_path: Path, strict: bool = False) -> dict[str, Any]:
    try:
        content = file_path.read_text(encoding="utf-8")
    except OSError as exc:
        return create_report([issue("ERROR", "file", str(exc))], strict)
    spec_name = file_path.parent.name
    return validate_spec_content(spec_name, content, strict)


def _apply_spec_rules(spec: Any, content: str) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    for structural in find_main_spec_structure_issues(content):
        issues.append(issue("ERROR", "file", structural.message, structural.line))
    if _purpose_placeholder(spec.overview):
        issues.append(issue("WARNING", "overview", MESSAGES["PURPOSE_IS_PLACEHOLDER"]))
    elif len(spec.overview) < MIN_PURPOSE_LENGTH:
        issues.append(issue("WARNING", "overview", MESSAGES["PURPOSE_TOO_BRIEF"]))
    for index, req in enumerate(spec.requirements):
        if len(req.text) > MAX_REQUIREMENT_TEXT_LENGTH:
            issues.append(issue("WARNING", f"requirements[{index}]", MESSAGES["REQUIREMENT_TOO_LONG"]))
        if not req.scenarios:
            issues.append(
                issue(
                    "WARNING",
                    f"requirements[{index}].scenarios",
                    f"{MESSAGES['REQUIREMENT_NO_SCENARIOS']}. {MESSAGES['GUIDE_SCENARIO_FORMAT']}",
                )
            )
    for index, block in enumerate(extract_requirements_section(content).body_blocks):
        requirement_text = _extract_requirement_text(block.raw)
        if not requirement_text:
            issues.append(issue("ERROR", f"requirements[{index}]", _missing_shall_message(f'Requirement "{block.name}"', block.name)))
        elif not contains_shall_or_must(requirement_text):
            issues.append(
                issue(
                    "WARNING",
                    f"requirements[{index}]",
                    _missing_shall_message(f'Requirement "{block.name}"', block.name, True),
                )
            )
        issues.extend(_scenario_step_issues(block.raw, f'Requirement "{block.name}"', f"requirements[{index}].scenarios"))
    return issues


def validate_change_delta_specs(
    change_dir: Path,
    *,
    strict: bool = False,
    main_specs_dir: Path | None = None,
    project_root: Path | None = None,
) -> dict[str, Any]:
    issues: list[dict[str, Any]] = []
    specs_dir = change_dir / "specs"
    total_deltas = 0
    has_root_level_spec = (specs_dir / "spec.md").is_file()
    missing_header_specs: list[str] = []
    empty_section_specs: list[dict[str, Any]] = []

    if has_root_level_spec:
        issues.append(
            issue(
                "ERROR",
                "spec.md",
                "Delta spec found at specs/spec.md. Delta specs must live under a capability path (e.g. specs/<capability-path>/spec.md) — a file at the specs/ root is ignored when the change is applied or archived.",
            )
        )

    discovered = discover_spec_files(specs_dir)
    for spec in discovered:
        spec_file = Path(spec["specFile"])
        try:
            content = spec_file.read_text(encoding="utf-8")
        except OSError:
            continue
        plan = parse_delta_spec(content)
        entry_path = str(spec_file.relative_to(specs_dir)).replace("\\", "/")
        for stray in plan.skipped_headers:
            nameless = stray.header.lower() in {"requirement", "requirement:"}
            issues.append(
                issue(
                    "INFO",
                    entry_path,
                    (
                        f'Header "### {stray.header}" in {stray.section} is missing a requirement name and is ignored by validation. Add a name, e.g. "### Requirement: <name>".'
                        if nameless
                        else f'Header "### {stray.header}" in {stray.section} is not a "### Requirement:" header and is ignored by validation. Use "### Requirement: {stray.header}" if it should be validated as a requirement.'
                    ),
                    stray.line,
                )
            )
        for unpaired in plan.unpaired_renames:
            missing = "TO" if unpaired.side == "FROM" else "FROM"
            issues.append(
                issue(
                    "ERROR",
                    entry_path,
                    f'RENAMED {unpaired.side}: "{unpaired.name}" has no matching {missing}: line. Write each rename as a FROM: line followed immediately by its TO: line.',
                    unpaired.line,
                )
            )
        for orphan in plan.orphaned_requirements:
            where = f'under "## {orphan.section}"' if orphan.section else 'above the first "## " section'
            issues.append(
                issue(
                    "ERROR" if is_unrecognized_delta_section(orphan.section) else "WARNING",
                    entry_path,
                    f'Requirement "{orphan.name}" is {where}, which is not a delta section, so it is ignored. Move it under "## ADDED Requirements", "## MODIFIED Requirements", "## REMOVED Requirements", or "## RENAMED Requirements".',
                    orphan.line,
                )
            )
        for lost in plan.unapplied_content:
            issues.append(
                issue(
                    "WARNING",
                    entry_path,
                    f"{describe_unapplied_content(lost, True)} is not carried into the main spec by archive. Move it into a requirement, or into proposal.md or design.md.",
                    lost.line,
                )
            )

        section_names = []
        if plan.section_presence["added"]:
            section_names.append("## ADDED Requirements")
        if plan.section_presence["modified"]:
            section_names.append("## MODIFIED Requirements")
        if plan.section_presence["removed"]:
            section_names.append("## REMOVED Requirements")
        if plan.section_presence["renamed"]:
            section_names.append("## RENAMED Requirements")
        has_entries = bool(plan.added or plan.modified or plan.removed or plan.renamed)
        if not has_entries:
            if section_names:
                empty_section_specs.append({"path": entry_path, "sections": section_names})
            else:
                missing_header_specs.append(entry_path)

        added_names: set[str] = set()
        modified_names: set[str] = set()
        removed_names: set[str] = set()
        renamed_from: set[str] = set()
        renamed_to: set[str] = set()

        for block in plan.added:
            key = normalize_requirement_name(block.name)
            total_deltas += 1
            if key in added_names:
                issues.append(issue("ERROR", entry_path, f'Duplicate requirement in ADDED: "{block.name}"'))
            else:
                added_names.add(key)
            requirement_text = _extract_requirement_text(block.raw)
            if not requirement_text:
                issues.append(
                    issue(
                        "ERROR",
                        entry_path,
                        _missing_shall_message(f'ADDED "{block.name}"', block.name)
                        if contains_shall_or_must(block.name)
                        else f'ADDED "{block.name}" is missing requirement text',
                    )
                )
            elif not contains_shall_or_must(requirement_text):
                issues.append(issue("WARNING", entry_path, _missing_shall_message(f'ADDED "{block.name}"', block.name, True)))
            if requirement_text and len(requirement_text) > MAX_REQUIREMENT_TEXT_LENGTH:
                issues.append(issue("WARNING", entry_path, f'ADDED "{block.name}": {MESSAGES["REQUIREMENT_TOO_LONG"]}'))
            if count_scenarios(block.raw.split("\n")[1:]) < 1:
                issues.append(issue("ERROR", entry_path, f'ADDED "{block.name}" must include at least one scenario{_empty_scenario_hint(block.raw)}'))
            issues.extend(_scenario_step_issues(block.raw, f'ADDED "{block.name}"', entry_path))

        for block in plan.modified:
            key = normalize_requirement_name(block.name)
            total_deltas += 1
            if key in modified_names:
                issues.append(issue("ERROR", entry_path, f'Duplicate requirement in MODIFIED: "{block.name}"'))
            else:
                modified_names.add(key)
            requirement_text = _extract_requirement_text(block.raw)
            if not requirement_text:
                issues.append(
                    issue(
                        "ERROR",
                        entry_path,
                        _missing_shall_message(f'MODIFIED "{block.name}"', block.name)
                        if contains_shall_or_must(block.name)
                        else f'MODIFIED "{block.name}" is missing requirement text',
                    )
                )
            elif not contains_shall_or_must(requirement_text):
                issues.append(issue("WARNING", entry_path, _missing_shall_message(f'MODIFIED "{block.name}"', block.name, True)))
            if count_scenarios(block.raw.split("\n")[1:]) < 1:
                issues.append(issue("ERROR", entry_path, f'MODIFIED "{block.name}" must include at least one scenario{_empty_scenario_hint(block.raw)}'))
            issues.extend(_scenario_step_issues(block.raw, f'MODIFIED "{block.name}"', entry_path))

        if main_specs_dir and plan.modified:
            main_spec_file = main_specs_dir.joinpath(*spec["id"].split("/"), "spec.md")
            issues.extend(_main_spec_modified_issues(plan.modified, plan.renamed, main_spec_file, entry_path))

        for name in plan.removed:
            key = normalize_requirement_name(name)
            total_deltas += 1
            if key in removed_names:
                issues.append(issue("ERROR", entry_path, f'Duplicate requirement in REMOVED: "{name}"'))
            else:
                removed_names.add(key)

        for rename in plan.renamed:
            from_key = normalize_requirement_name(rename["from"])
            to_key = normalize_requirement_name(rename["to"])
            total_deltas += 1
            if from_key in renamed_from:
                issues.append(issue("ERROR", entry_path, f'Duplicate FROM in RENAMED: "{rename["from"]}"'))
            else:
                renamed_from.add(from_key)
            if to_key in renamed_to:
                issues.append(issue("ERROR", entry_path, f'Duplicate TO in RENAMED: "{rename["to"]}"'))
            else:
                renamed_to.add(to_key)

        for name in modified_names:
            if name in removed_names:
                issues.append(issue("ERROR", entry_path, f'Requirement present in both MODIFIED and REMOVED: "{name}"'))
            if name in added_names:
                issues.append(issue("ERROR", entry_path, f'Requirement present in both MODIFIED and ADDED: "{name}"'))
        for name in added_names:
            if name in removed_names:
                issues.append(issue("ERROR", entry_path, f'Requirement present in both ADDED and REMOVED: "{name}"'))
        for rename in plan.renamed:
            from_key = normalize_requirement_name(rename["from"])
            to_key = normalize_requirement_name(rename["to"])
            if from_key in modified_names:
                issues.append(issue("ERROR", entry_path, f'MODIFIED references old name from RENAMED. Use new header for "{rename["to"]}"'))
            if to_key in added_names:
                issues.append(issue("ERROR", entry_path, f'RENAMED TO collides with ADDED for "{rename["to"]}"'))
            removed_fold = next((item for item in removed_names if fold_requirement_name(item) == fold_requirement_name(from_key)), None)
            if removed_fold is not None:
                extra = "" if removed_fold == from_key else f' (REMOVED spells it "{removed_fold}")'
                issues.append(issue("ERROR", entry_path, f'Requirement present in both RENAMED and REMOVED: "{rename["from"]}"{extra}'))

    if main_specs_dir:
        already = {item["path"] for item in issues if item["level"] == "ERROR"}
        already.update(missing_header_specs)
        already.update(item["path"] for item in empty_section_specs)
        issues.extend(_archive_blockers(change_dir, main_specs_dir, already))

    unread = find_unread_delta_files(specs_dir)
    for file in unread:
        issues.append(
            issue(
                "ERROR",
                file["path"],
                f"Delta spec found at specs/{file['path']}. Delta specs must be a spec.md inside a capability folder — this file is ignored when the change is applied or archived. Move its requirements into specs/{file['expected']}.",
            )
        )

    for item in empty_section_specs:
        issues.append(
            issue(
                "ERROR",
                item["path"],
                f"Delta sections {_format_section_list(item['sections'])} were found, but no requirement entries parsed. Ensure each section includes at least one \"### Requirement:\" block (REMOVED may use bullet list syntax).",
            )
        )
    for path in missing_header_specs:
        issues.append(
            issue(
                "ERROR",
                path,
                'No delta sections found. Add headers such as "## ADDED Requirements" or move non-delta notes outside specs/.',
            )
        )

    marker = read_skip_specs_marker(change_dir)
    if marker.get("invalidReason"):
        issues.append(issue("ERROR", METADATA_FILENAME, f"{MESSAGES['CHANGE_SKIP_SPECS_INVALID_METADATA']} ({marker['invalidReason']})"))
    unknown = read_unknown_change_metadata_keys(change_dir)
    if unknown:
        issues.append(issue("WARNING", METADATA_FILENAME, format_unknown_change_metadata_keys_message(unknown)))

    skip_specs = bool(marker.get("declared"))
    specs_dir_has_files = False
    if skip_specs:
        try:
            specs_dir_has_files = has_any_file_under(specs_dir)
        except OSError:
            specs_dir_has_files = True
        if specs_dir_has_files:
            issues.append(issue("ERROR", "file", MESSAGES["CHANGE_SKIP_SPECS_CONFLICT"]))

    if total_deltas == 0 and not has_root_level_spec and not unread:
        if skip_specs and not specs_dir_has_files:
            issues.append(issue("INFO", "file", MESSAGES["CHANGE_SKIP_SPECS_ACCEPTED"]))
        elif not skip_specs:
            issues.append(issue("ERROR", "file", f"{MESSAGES['CHANGE_NO_DELTAS']}. {MESSAGES['GUIDE_NO_DELTAS']}"))

    if project_root:
        issues.extend(_task_file_issues(change_dir))

    return create_report(issues, strict)


def _main_spec_modified_issues(modified, renamed, main_spec_file: Path, entry_path: str) -> list[dict[str, Any]]:
    try:
        main_content = main_spec_file.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    except OSError as exc:
        return [
            issue(
                "ERROR",
                entry_path,
                f"Could not read {main_spec_file} to check the MODIFIED requirements against it ({exc}). Archive reads the same file, so fix the file before archiving.",
            )
        ]
    current_blocks = {
        normalize_requirement_name(block.name): block for block in extract_requirements_section(main_content).body_blocks
    }
    renamed_from = {normalize_requirement_name(item["to"]): normalize_requirement_name(item["from"]) for item in renamed}

    def current_block_for(name: str):
        visited = set()
        key = name
        while key is not None and key not in visited:
            block = current_blocks.get(key)
            if block:
                return block
            visited.add(key)
            key = renamed_from.get(key)
        return None

    renamed_away = {normalize_requirement_name(item["from"]) for item in renamed}
    issues: list[dict[str, Any]] = []
    for block in modified:
        key = normalize_requirement_name(block.name)
        if key in renamed_away:
            continue
        current = current_block_for(key)
        if not current:
            continue
        next_text = _extract_requirement_text(block.raw)
        current_len = len(_extract_requirement_text(current.raw) or "")
        if next_text and len(next_text) > MAX_REQUIREMENT_TEXT_LENGTH and len(next_text) > current_len:
            issues.append(issue("WARNING", entry_path, f'MODIFIED "{block.name}": {MESSAGES["REQUIREMENT_TOO_LONG"]}'))
        diff = diff_scenario_names(current, block)
        if not diff["missing"]:
            continue
        issues.append(
            issue(
                "ERROR",
                entry_path,
                f'MODIFIED "{block.name}" omits scenario(s) the current spec still has: '
                + ", ".join(f'"{name}"' for name in diff["missing"])
                + f". {describe_scenario_balance(diff)} "
                + "Copy the omitted scenarios into the MODIFIED block (a MODIFIED requirement replaces the whole block, so archive refuses to drop them).",
            )
        )
    return issues


def _archive_blockers(change_dir: Path, main_specs_dir: Path, already: set[str]) -> list[dict[str, Any]]:
    from _openspec.merge import build_updated_spec, find_spec_updates

    issues: list[dict[str, Any]] = []
    try:
        updates = find_spec_updates(change_dir, main_specs_dir)
    except Exception as exc:
        return [issue("INFO", "specs", f"Could not check archive merge conflicts: {exc}")]
    for update in updates:
        entry_path = f"{update['id']}/spec.md"
        if entry_path in already:
            continue
        try:
            build_updated_spec(update, change_dir.name, silent=True)
        except OSError:
            continue
        except Exception as exc:
            issues.append(issue("INFO", entry_path, f"Archive would refuse this delta: {exc}"))
    return issues


def _task_file_issues(change_dir: Path) -> list[dict[str, Any]]:
    tasks = change_dir / "tasks.md"
    if not tasks.is_file():
        return []
    content = tasks.read_text(encoding="utf-8")
    issues: list[dict[str, Any]] = []
    if "- [" not in content and "* [" not in content:
        issues.append(issue("WARNING", "tasks.md", "No task checkboxes found in tasks.md"))
    return issues


def _format_section_list(sections: list[str]) -> str:
    if not sections:
        return ""
    if len(sections) == 1:
        return sections[0]
    return f"{', '.join(sections[:-1])} and {sections[-1]}"


def validate_change_proposal(proposal_path: Path, strict: bool = False) -> dict[str, Any]:
    from _openspec.parsers import parse_change_with_deltas

    issues: list[dict[str, Any]] = []
    try:
        content = proposal_path.read_text(encoding="utf-8")
        change = parse_change_with_deltas(content, str(proposal_path.parent))
        if len(change["why"]) < MIN_WHY_SECTION_LENGTH:
            issues.append(issue("ERROR", "why", MESSAGES["CHANGE_WHY_TOO_SHORT"]))
        if len(change["why"]) > MAX_WHY_SECTION_LENGTH:
            issues.append(issue("ERROR", "why", MESSAGES["CHANGE_WHY_TOO_LONG"]))
        if not change["whatChanges"]:
            issues.append(issue("ERROR", "whatChanges", "What Changes section cannot be empty"))
        marker = read_skip_specs_marker(proposal_path.parent)
        if not change["deltas"] and not marker.get("declared"):
            issues.append(issue("ERROR", "deltas", f"{MESSAGES['CHANGE_NO_DELTAS']}. {MESSAGES['GUIDE_NO_DELTAS']}"))
        if len(change["deltas"]) > MAX_DELTAS_PER_CHANGE:
            issues.append(issue("WARNING", "deltas", f"Consider splitting changes with more than {MAX_DELTAS_PER_CHANGE} deltas"))
    except Exception as exc:
        message = str(exc)
        if "Why section" in message or "What Changes section" in message:
            message = f"{message}. {MESSAGES['GUIDE_MISSING_CHANGE_SECTIONS']}"
        issues.append(issue("ERROR", "file", message))
    return create_report(issues, strict)

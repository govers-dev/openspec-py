"""Apply delta specs onto main specs."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from _openspec.discovery import discover_spec_files
from _openspec.parsers import (
    MarkdownParser,
    build_code_fence_mask,
    describe_scenario_balance,
    describe_unapplied_content,
    diff_scenario_names,
    extract_requirements_section,
    find_frontmatter_end,
    find_main_spec_structure_issues,
    fold_requirement_name,
    is_unrecognized_delta_section,
    mask_html_comments,
    normalize_content,
    normalize_requirement_name,
    parse_delta_spec,
)
from _openspec.validation import (
    MIN_PURPOSE_LENGTH,
    PURPOSE_PLACEHOLDER_PREFIX,
    PURPOSE_PLACEHOLDER_SUFFIX,
    validate_spec_content,
)


def find_spec_updates(change_dir: Path, main_specs_dir: Path) -> list[dict[str, Any]]:
    updates = []
    for spec in discover_spec_files(change_dir / "specs"):
        target = main_specs_dir.joinpath(*spec["id"].split("/"), "spec.md")
        updates.append(
            {
                "id": spec["id"],
                "source": spec["specFile"],
                "target": str(target),
                "exists": target.is_file(),
            }
        )
    return updates


def extract_purpose_section(content: str) -> str | None:
    lines = normalize_content(content).split("\n")
    frontmatter_end = find_frontmatter_end(lines)
    for i in range(frontmatter_end):
        lines[i] = ""
    masked = mask_html_comments(lines, build_code_fence_mask(lines))
    fence_mask = build_code_fence_mask(masked)
    start = next(
        (
            i
            for i, line in enumerate(masked)
            if not fence_mask[i] and re.match(r"^##\s+Purpose(?:[ \t]+#+)?\s*$", line, re.I)
        ),
        -1,
    )
    if start == -1:
        return None
    end = len(masked)
    for i in range(start + 1, len(masked)):
        if not fence_mask[i] and re.match(r"^##\s+", masked[i]):
            end = i
            break
    has_prose = "\n".join(masked[i] for i in range(start + 1, end) if not fence_mask[i]).strip()
    if not has_prose:
        return None
    body = "\n".join(lines[start + 1 : end]).strip()
    return body or None


def build_spec_skeleton(spec_folder_name: str, change_name: str, purpose: str | None = None) -> str:
    purpose_body = (purpose or "").strip() or f"{PURPOSE_PLACEHOLDER_PREFIX}{change_name}{PURPOSE_PLACEHOLDER_SUFFIX}"
    return f"# {spec_folder_name} Specification\n\n## Purpose\n\n{purpose_body}\n\n## Requirements\n"


def readable_overview(skeleton: str, spec_name: str) -> str | None:
    if "<!--" in skeleton:
        return None
    if find_main_spec_structure_issues(skeleton):
        return None
    try:
        return MarkdownParser(skeleton).parse_spec(spec_name).overview.strip() or None
    except Exception:
        return None


def normalize_block_raw(raw: str) -> str:
    return normalize_content(raw).strip()


def collapse_blank_runs_outside_fences(content: str) -> str:
    lines = content.split("\n")
    mask = build_code_fence_mask(lines)
    kept: list[str] = []
    blank_run = 0
    for i, line in enumerate(lines):
        if mask[i]:
            blank_run = 0
            kept.append(line)
            continue
        if line == "":
            blank_run += 1
            if blank_run > 1:
                continue
            kept.append(line)
            continue
        blank_run = 0
        kept.append(line)
    return "\n".join(kept)


def build_updated_spec(update: dict[str, Any], change_name: str, silent: bool = False) -> dict[str, Any]:
    warnings: list[str] = []

    def warn(message: str) -> None:
        warnings.append(message)

    change_content = Path(update["source"]).read_text(encoding="utf-8")
    plan = parse_delta_spec(change_content)
    spec_name = update["id"]

    if plan.unpaired_renames:
        first = plan.unpaired_renames[0]
        missing = "TO" if first.side == "FROM" else "FROM"
        raise ValueError(
            f"{spec_name} validation failed - RENAMED entry on line {first.line} has no matching {missing}: "
            f'for header "### Requirement: {first.name}". '
            "Write each rename as a FROM: line followed immediately by its TO: line."
        )

    misplaced = next((item for item in plan.orphaned_requirements if is_unrecognized_delta_section(item.section)), None)
    if misplaced:
        raise ValueError(
            f'{spec_name} validation failed - requirement "{misplaced.name}" (line {misplaced.line}) is under '
            f'"## {misplaced.section}", which is not a delta section, so it would not be applied. '
            "Move it under ADDED/MODIFIED/REMOVED/RENAMED Requirements."
        )
    for orphan in plan.orphaned_requirements:
        where = f'under "## {orphan.section}"' if orphan.section else 'above the first "## " section'
        warn(
            f'{spec_name} - requirement "{orphan.name}" (line {orphan.line}) is {where}, '
            "which is not a delta section, so it was not applied. "
            "Move it under ADDED/MODIFIED/REMOVED/RENAMED Requirements."
        )
    if plan.has_frontmatter:
        warn(f"{spec_name} - frontmatter (line 1) is not carried into the main spec. It stays with the change.")
    for lost in plan.unapplied_content:
        warn(f"{spec_name} - {describe_unapplied_content(lost)} (line {lost.line}) is not carried into the main spec.")

    added_names: set[str] = set()
    for add in plan.added:
        name = normalize_requirement_name(add.name)
        if name in added_names:
            raise ValueError(f'{spec_name} validation failed - duplicate requirement in ADDED for header "### Requirement: {add.name}"')
        added_names.add(name)
    modified_names: set[str] = set()
    for mod in plan.modified:
        name = normalize_requirement_name(mod.name)
        if name in modified_names:
            raise ValueError(f'{spec_name} validation failed - duplicate requirement in MODIFIED for header "### Requirement: {mod.name}"')
        modified_names.add(name)
    removed_names: set[str] = set()
    for rem in plan.removed:
        name = normalize_requirement_name(rem)
        if name in removed_names:
            raise ValueError(f'{spec_name} validation failed - duplicate requirement in REMOVED for header "### Requirement: {rem}"')
        removed_names.add(name)
    renamed_from: set[str] = set()
    renamed_to: set[str] = set()
    for rename in plan.renamed:
        from_norm = normalize_requirement_name(rename["from"])
        to_norm = normalize_requirement_name(rename["to"])
        if from_norm in renamed_from:
            raise ValueError(f'{spec_name} validation failed - duplicate FROM in RENAMED for header "### Requirement: {rename["from"]}"')
        if to_norm in renamed_to:
            raise ValueError(f'{spec_name} validation failed - duplicate TO in RENAMED for header "### Requirement: {rename["to"]}"')
        renamed_from.add(from_norm)
        renamed_to.add(to_norm)

    conflicts = []
    for name in modified_names:
        if name in removed_names:
            conflicts.append((name, "MODIFIED", "REMOVED"))
        if name in added_names:
            conflicts.append((name, "MODIFIED", "ADDED"))
    for name in added_names:
        if name in removed_names:
            conflicts.append((name, "ADDED", "REMOVED"))
    for rename in plan.renamed:
        from_norm = normalize_requirement_name(rename["from"])
        to_norm = normalize_requirement_name(rename["to"])
        removed_fold = next((item for item in removed_names if fold_requirement_name(item) == fold_requirement_name(from_norm)), None)
        if removed_fold is not None:
            extra = "" if removed_fold == from_norm else f' (REMOVED spells it "{removed_fold}")'
            raise ValueError(
                f'{spec_name} validation failed - requirement present in multiple sections (RENAMED and REMOVED) for header "### Requirement: {rename["from"]}"{extra}'
            )
        if from_norm in modified_names:
            raise ValueError(
                f'{spec_name} validation failed - when a rename exists, MODIFIED must reference the NEW header "### Requirement: {rename["to"]}"'
            )
        if to_norm in added_names:
            raise ValueError(
                f'{spec_name} validation failed - RENAMED TO header collides with ADDED for "### Requirement: {rename["to"]}"'
            )
    if conflicts:
        name, a, b = conflicts[0]
        raise ValueError(
            f'{spec_name} validation failed - requirement present in multiple sections ({a} and {b}) for header "### Requirement: {name}"'
        )
    if not (plan.added or plan.modified or plan.removed or plan.renamed):
        raise ValueError(
            f"Delta parsing found no operations for {update['id']}. Provide ADDED/MODIFIED/REMOVED/RENAMED sections in change spec."
        )

    delta_purpose = extract_purpose_section(change_content)
    target_path = Path(update["target"])
    is_new_spec = False
    if target_path.is_file():
        target_content = target_path.read_text(encoding="utf-8")
        if delta_purpose:
            existing_purpose = extract_purpose_section(target_content)
            if existing_purpose and existing_purpose != delta_purpose:
                warn(
                    f"{spec_name} - delta Purpose ignored; {spec_name} already has one. "
                    f"Edit {update['target']} directly to change it."
                )
    else:
        if plan.modified or plan.renamed:
            raise ValueError(
                f"{spec_name}: target spec does not exist; only ADDED requirements are allowed for new specs. MODIFIED and RENAMED operations require an existing spec."
            )
        if plan.removed:
            warn(f"{spec_name} - {len(plan.removed)} REMOVED requirement(s) ignored for new spec (nothing to remove).")
        is_new_spec = True
        target_content = build_spec_skeleton(spec_name, change_name, delta_purpose)
        overview = readable_overview(target_content, spec_name) if delta_purpose else None
        if delta_purpose and not overview:
            target_content = build_spec_skeleton(spec_name, change_name)
            warn(f"{spec_name} - delta Purpose ignored (it would leave the new spec unreadable); wrote the placeholder Purpose instead.")
        elif overview and len(overview) < MIN_PURPOSE_LENGTH:
            warn(
                f"{spec_name} - carried Purpose is under {MIN_PURPOSE_LENGTH} characters; "
                "openspec validate --strict reports it as too brief."
            )

    structure_issues = find_main_spec_structure_issues(target_content)
    if structure_issues:
        details = "\n".join(f"line {item.line}: {item.message}" for item in structure_issues)
        raise ValueError(f"{spec_name}: target spec is structurally invalid and cannot be updated until fixed:\n{details}")

    parts = extract_requirements_section(target_content)
    name_to_block = {normalize_requirement_name(block.name): block for block in parts.body_blocks}
    ordered_keys = [normalize_requirement_name(block.name) for block in parts.body_blocks]

    renamed_applied = 0
    for rename in plan.renamed:
        source = normalize_requirement_name(rename["from"])
        dest = normalize_requirement_name(rename["to"])
        if source not in name_to_block:
            if dest in name_to_block:
                near = next(
                    (key for key in name_to_block if key != dest and fold_requirement_name(key) == fold_requirement_name(source)),
                    None,
                )
                if near is not None:
                    raise ValueError(
                        f'{spec_name} RENAMED failed for header "### Requirement: {rename["from"]}" - source not found, but "### Requirement: {name_to_block[near].name}" exists; fix the header to match it exactly'
                    )
                continue
            raise ValueError(f'{spec_name} RENAMED failed for header "### Requirement: {rename["from"]}" - source not found')
        if dest in name_to_block:
            raise ValueError(f'{spec_name} RENAMED failed for header "### Requirement: {rename["to"]}" - target already exists')
        near = next(
            (key for key in name_to_block if key != source and fold_requirement_name(key) == fold_requirement_name(dest)),
            None,
        )
        if near is not None:
            raise ValueError(
                f'{spec_name} RENAMED failed for header "### Requirement: {rename["to"]}" - "### Requirement: {name_to_block[near].name}" already exists and differs only in case or spacing; choose a distinct name'
            )
        block = name_to_block.pop(source)
        new_header = f"### Requirement: {dest}"
        raw_lines = block.raw.split("\n")
        raw_lines[0] = new_header
        from _openspec.parsers import RequirementBlock

        name_to_block[dest] = RequirementBlock(header_line=new_header, name=dest, raw="\n".join(raw_lines))
        if source in ordered_keys:
            ordered_keys[ordered_keys.index(source)] = dest
        renamed_applied += 1

    removed_applied = 0
    for name in plan.removed:
        key = normalize_requirement_name(name)
        if key not in name_to_block:
            if not is_new_spec:
                near = next((item for item in name_to_block if fold_requirement_name(item) == fold_requirement_name(key)), None)
                if near is not None:
                    raise ValueError(
                        f'{spec_name} REMOVED failed for header "### Requirement: {name}" - not found, but "### Requirement: {name_to_block[near].name}" exists; fix the header to match it exactly'
                    )
                warn(f'{spec_name} - REMOVED requirement "{name}" is not in the current spec; treating it as already removed.')
            continue
        del name_to_block[key]
        removed_applied += 1

    modified_applied = 0
    for mod in plan.modified:
        key = normalize_requirement_name(mod.name)
        current = name_to_block.get(key)
        if not current:
            raise ValueError(f'{spec_name} MODIFIED failed for header "### Requirement: {mod.name}" - not found')
        header_match = re.match(r"^###\s*Requirement:\s*(.+)\s*$", mod.raw.split("\n")[0], re.I)
        if not header_match or normalize_requirement_name(header_match.group(1)) != key:
            raise ValueError(f'{spec_name} MODIFIED failed for header "### Requirement: {mod.name}" - header mismatch in content')
        scenario_diff = diff_scenario_names(current, mod)
        if scenario_diff["missing"]:
            raise ValueError(
                f'{spec_name} MODIFIED failed for header "### Requirement: {mod.name}" - current spec contains scenario(s) not present in the modified block: '
                + ", ".join(f'"{name}"' for name in scenario_diff["missing"])
                + f". {describe_scenario_balance(scenario_diff)} Refresh the change spec before archiving to avoid dropping scenarios."
            )
        if normalize_block_raw(current.raw) != normalize_block_raw(mod.raw):
            modified_applied += 1
        name_to_block[key] = mod

    added_applied = 0
    for add in plan.added:
        key = normalize_requirement_name(add.name)
        existing = name_to_block.get(key)
        if existing:
            if normalize_block_raw(existing.raw) == normalize_block_raw(add.raw):
                continue
            raise ValueError(f'{spec_name} ADDED failed for header "### Requirement: {add.name}" - already exists')
        near = next((item for item in name_to_block if fold_requirement_name(item) == fold_requirement_name(key)), None)
        if near is not None:
            raise ValueError(
                f'{spec_name} ADDED failed for header "### Requirement: {add.name}" - "### Requirement: {name_to_block[near].name}" already exists and differs only in case or spacing; use MODIFIED with that exact header to change it, or choose a distinct name'
            )
        name_to_block[key] = add
        added_applied += 1

    kept_order = []
    seen: set[str] = set()
    for index, block in enumerate(parts.body_blocks):
        key = ordered_keys[index]
        replacement = name_to_block.get(key)
        if replacement:
            kept_order.append(replacement)
            seen.add(key)
    for key, block in name_to_block.items():
        if key not in seen:
            kept_order.append(block)

    req_body = "\n\n".join(
        part
        for part in [parts.preamble.strip() if parts.preamble.strip() else "", *[block.raw for block in kept_order]]
        if part
    ).rstrip()
    rebuilt = (
        collapse_blank_runs_outside_fences(
            "\n\n".join(part for part in [parts.before.rstrip(), parts.header_line, req_body, parts.after.strip()] if part)
        ).rstrip()
        + "\n"
    )
    return {
        "rebuilt": rebuilt,
        "counts": {
            "added": added_applied,
            "modified": modified_applied,
            "removed": removed_applied,
            "renamed": renamed_applied,
        },
        "warnings": warnings,
        "noRequirementBlocks": len(kept_order) == 0,
    }


def is_retirable_spec(spec_name: str, rebuilt: str) -> bool:
    report = validate_spec_content(spec_name, rebuilt)
    errors = [item for item in report["issues"] if item["level"] == "ERROR"]
    return bool(errors) and all("at least one requirement" in item["message"] for item in errors)

"""Markdown, spec, and delta-spec parsers matching upstream OpenSpec behavior."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

REQUIREMENT_HEADER_REGEX = re.compile(r"^###\s*Requirement:\s*(.+)\s*$", re.I)
REQUIREMENTS_SECTION_HEADER_REGEX = re.compile(r"^##\s+Requirements(?:[ \t]+#+)?\s*$", re.I)
SCENARIO_HEADER = re.compile(r"^####\s+")
HEADER_LINE = re.compile(r"^#{1,6}\s")
METADATA_LINE = re.compile(r"^\*\*[^*]+\*\*:")
DELTA_SECTION_TITLES = {
    "added requirements",
    "modified requirements",
    "removed requirements",
    "renamed requirements",
}
FRONTMATTER_KEY_REGEX = re.compile(
    r'^(?:"[^"]+"|\'[^\']+\'|[\w.-]+)\s*:(?:\s|$)',
    re.UNICODE,
)


def normalize_content(content: str) -> str:
    return content.replace("\ufeff", "").replace("\r\n", "\n").replace("\r", "\n")


def strip_closing_sequence(title: str) -> str:
    return re.sub(r"[ \t]+#+[ \t]*$", "", title).strip()


def normalize_requirement_name(name: str) -> str:
    return strip_closing_sequence(name)


def fold_requirement_name(name: str) -> str:
    return re.sub(r"\s+", " ", normalize_requirement_name(name).lower())


def scenario_name_from_header_text(header_text: str) -> str:
    text = re.sub(r"[ \t]+#+[ \t]*$", "", header_text)
    text = re.sub(r"^Scenario:\s*", "", text, flags=re.I)
    return text.strip()


def get_fence_marker(line: str) -> tuple[str, int] | None:
    match = re.match(r"^\s*(`{3,}|~{3,})(.*)", line)
    if not match:
        return None
    if match.group(1)[0] == "`" and "`" in match.group(2):
        return None
    return match.group(1)[0], len(match.group(1))


def is_closing_fence(line: str, marker: str, length: int) -> bool:
    match = re.match(r"^\s*(`{3,}|~{3,})\s*$", line)
    return bool(match and match.group(1)[0] == marker and len(match.group(1)) >= length)


def build_code_fence_mask(lines: list[str]) -> list[bool]:
    mask = [False] * len(lines)
    active: tuple[str, int] | None = None
    for i, line in enumerate(lines):
        if active is None:
            fence = get_fence_marker(line)
            if fence:
                active = fence
                mask[i] = True
            continue
        mask[i] = True
        if is_closing_fence(line, active[0], active[1]):
            active = None
    return mask


def has_scenario_body(body: str) -> bool:
    return bool(body.strip())


def contains_shall_or_must(text: str) -> bool:
    return bool(re.search(r"\b(SHALL|MUST)\b", text))


def extract_requirement_body(body_lines: list[str]) -> str:
    mask = build_code_fence_mask(body_lines)
    captured: list[str] = []
    metadata: list[str] = []
    for i, line in enumerate(body_lines):
        if mask[i]:
            continue
        if HEADER_LINE.match(line):
            break
        trimmed = line.strip()
        if not trimmed:
            continue
        if METADATA_LINE.match(trimmed):
            metadata.append(trimmed)
            continue
        captured.append(trimmed)
    if captured:
        return "\n".join(captured)
    return "\n".join(metadata)


def extract_requirement_text(header_title: str, body_lines: list[str]) -> str:
    return extract_requirement_body(body_lines) or header_title.strip()


def _read_scenario_bodies(body_lines: list[str]) -> list[str]:
    mask = build_code_fence_mask(body_lines)
    bodies: list[str] = []
    for i, line in enumerate(body_lines):
        if mask[i] or not SCENARIO_HEADER.match(line):
            continue
        end = i + 1
        while end < len(body_lines) and (mask[end] or not re.match(r"^#{1,4}\s", body_lines[end])):
            end += 1
        bodies.append("\n".join(body_lines[i + 1 : end]))
    return bodies


def count_scenarios(body_lines: list[str]) -> int:
    return sum(1 for body in _read_scenario_bodies(body_lines) if has_scenario_body(body))


def count_empty_scenarios(body_lines: list[str]) -> int:
    return sum(1 for body in _read_scenario_bodies(body_lines) if not has_scenario_body(body))


BOLD_TRIGGER_STEP = re.compile(r"(?:\*\*|__)(?:WHEN|GIVEN):?(?:\*\*|__)", re.I)
BARE_TRIGGER_STEP = re.compile(r"\b(?:WHEN|GIVEN)\b")
BOLD_OUTCOME_STEP = re.compile(r"(?:\*\*|__)THEN:?(?:\*\*|__)", re.I)
BARE_OUTCOME_STEP = re.compile(r"\bTHEN\b")


def scenario_step_coverage(scenario_raw: str) -> tuple[bool, bool]:
    lines = normalize_content(scenario_raw).split("\n")
    mask = build_code_fence_mask(lines)
    has_trigger = False
    has_outcome = False
    for i in range(1, len(lines)):
        if mask[i]:
            continue
        line = lines[i]
        if BOLD_TRIGGER_STEP.search(line) or BARE_TRIGGER_STEP.search(line):
            has_trigger = True
        if BOLD_OUTCOME_STEP.search(line) or BARE_OUTCOME_STEP.search(line):
            has_outcome = True
    return has_trigger, has_outcome


def is_scenario_labeled_header(header_line: str) -> bool:
    return bool(re.match(r"^Scenario:\s*", SCENARIO_HEADER.sub("", header_line), re.I))


@dataclass
class Section:
    level: int
    title: str
    content: str
    children: list["Section"] = field(default_factory=list)


@dataclass
class Requirement:
    name: str
    text: str
    scenarios: list[dict[str, str]]


@dataclass
class Spec:
    name: str
    overview: str
    requirements: list[Requirement]
    metadata: dict[str, Any]


@dataclass
class RequirementBlock:
    header_line: str
    name: str
    raw: str


@dataclass
class RequirementsSectionParts:
    before: str
    header_line: str
    preamble: str
    body_blocks: list[RequirementBlock]
    after: str


@dataclass
class SkippedHeader:
    header: str
    section: str
    line: int


@dataclass
class UnpairedRename:
    side: str
    name: str
    line: int


@dataclass
class OrphanedRequirement:
    name: str
    section: str | None
    line: int


@dataclass
class UnappliedContent:
    section: str | None
    line: int


@dataclass
class DeltaPlan:
    added: list[RequirementBlock]
    modified: list[RequirementBlock]
    removed: list[str]
    removed_blocks: list[RequirementBlock]
    renamed: list[dict[str, str]]
    unpaired_renames: list[UnpairedRename]
    orphaned_requirements: list[OrphanedRequirement]
    unapplied_content: list[UnappliedContent]
    has_frontmatter: bool
    skipped_headers: list[SkippedHeader]
    section_presence: dict[str, bool]


class MarkdownParser:
    def __init__(self, content: str) -> None:
        normalized = normalize_content(content)
        self.lines = normalized.split("\n")
        self.code_fence_line_mask = build_code_fence_mask(self.lines)

    def parse_spec(self, name: str) -> Spec:
        sections = self.parse_sections()
        purpose = (self.find_section(sections, "Purpose").content if self.find_section(sections, "Purpose") else "")
        requirements_section = self.find_section(sections, "Requirements")
        if not purpose:
            raise ValueError("Spec must have a Purpose section")
        if not requirements_section:
            raise ValueError("Spec must have a Requirements section")
        return Spec(
            name=name,
            overview=purpose.strip(),
            requirements=self.parse_requirements(requirements_section),
            metadata={"version": "1.0.0", "format": "openspec"},
        )

    def parse_change(self, name: str) -> dict[str, Any]:
        sections = self.parse_sections()
        why = (self.find_section(sections, "Why").content if self.find_section(sections, "Why") else "")
        what = (
            self.find_section(sections, "What Changes").content
            if self.find_section(sections, "What Changes")
            else ""
        )
        if not why:
            raise ValueError("Change must have a Why section")
        if not what:
            raise ValueError("Change must have a What Changes section")
        return {
            "name": name,
            "why": why.strip(),
            "whatChanges": what.strip(),
            "deltas": self.parse_deltas(what),
            "metadata": {"version": "1.0.0", "format": "openspec-change"},
        }

    def parse_sections(self) -> list[Section]:
        sections: list[Section] = []
        stack: list[Section] = []
        for i, line in enumerate(self.lines):
            if self.code_fence_line_mask[i]:
                continue
            header_match = re.match(r"^(#{1,6})\s+(.+)$", line)
            if not header_match:
                continue
            level = len(header_match.group(1))
            title = strip_closing_sequence(header_match.group(2))
            content = self.get_content_until_next_header(i + 1, level)
            section = Section(level=level, title=title, content=content)
            while stack and stack[-1].level >= level:
                stack.pop()
            if not stack:
                sections.append(section)
            else:
                stack[-1].children.append(section)
            stack.append(section)
        return sections

    def get_content_until_next_header(self, start_line: int, current_level: int) -> str:
        content_lines: list[str] = []
        for i in range(start_line, len(self.lines)):
            line = self.lines[i]
            header_match = None if self.code_fence_line_mask[i] else re.match(r"^(#{1,6})\s+", line)
            if header_match and len(header_match.group(1)) <= current_level:
                break
            content_lines.append(line)
        return "\n".join(content_lines).strip()

    def find_section(self, sections: list[Section], title: str) -> Section | None:
        for section in sections:
            if section.title.lower() == title.lower():
                return section
            child = self.find_section(section.children, title)
            if child:
                return child
        return None

    def parse_requirements(self, section: Section) -> list[Requirement]:
        requirements: list[Requirement] = []
        for child in section.children:
            text = extract_requirement_text(child.title, child.content.split("\n"))
            requirements.append(
                Requirement(
                    name=normalize_requirement_name(re.sub(r"^Requirement:\s*", "", child.title, flags=re.I)),
                    text=text,
                    scenarios=self.parse_scenarios(child),
                )
            )
        return requirements

    def parse_scenarios(self, requirement_section: Section) -> list[dict[str, str]]:
        scenarios: list[dict[str, str]] = []
        for scenario_section in requirement_section.children:
            if has_scenario_body(scenario_section.content):
                scenarios.append(
                    {
                        "name": scenario_name_from_header_text(scenario_section.title),
                        "rawText": scenario_section.content,
                    }
                )
        return scenarios

    def parse_deltas(self, content: str) -> list[dict[str, Any]]:
        deltas: list[dict[str, Any]] = []
        for line in content.split("\n"):
            match = re.match(r"^\s*-\s*\*\*([^*:]+)(?::\*\*|\*\*:)\s*(.+)$", line)
            if not match:
                continue
            spec_name = match.group(1).strip()
            description = match.group(2).strip()
            lower = description.lower()
            operation = "MODIFIED"
            if re.search(r"\brename(s|d|ing)?\b", lower) or re.search(r"\brenamed\s+(to|from)\b", lower):
                operation = "RENAMED"
            elif re.search(r"\badd(s|ed|ing)?\b", lower) or re.search(r"\bcreate(s|d|ing)?\b", lower) or re.search(r"\bnew\b", lower):
                operation = "ADDED"
            elif re.search(r"\bremove(s|d|ing)?\b", lower) or re.search(r"\bdelete(s|d|ing)?\b", lower):
                operation = "REMOVED"
            deltas.append({"spec": spec_name, "operation": operation, "description": description})
        return deltas


def extract_requirements_section(content: str) -> RequirementsSectionParts:
    normalized = normalize_content(content)
    lines = normalized.split("\n")
    fence_mask = build_code_fence_mask(lines)
    req_header_index = next(
        (i for i, line in enumerate(lines) if not fence_mask[i] and REQUIREMENTS_SECTION_HEADER_REGEX.match(line)),
        -1,
    )
    if req_header_index == -1:
        before = content.rstrip()
        return RequirementsSectionParts(
            before=(before + "\n\n") if before else "",
            header_line="## Requirements",
            preamble="",
            body_blocks=[],
            after="\n",
        )

    end_index = len(lines)
    for i in range(req_header_index + 1, len(lines)):
        if not fence_mask[i] and re.match(r"^##\s+", lines[i]):
            end_index = i
            break

    before = "\n".join(lines[:req_header_index])
    header_line = lines[req_header_index]
    section_body_lines = lines[req_header_index + 1 : end_index]
    section_body_mask = fence_mask[req_header_index + 1 : end_index]

    def is_requirement_header(cursor: int) -> bool:
        return (not section_body_mask[cursor]) and bool(REQUIREMENT_HEADER_REGEX.match(section_body_lines[cursor]))

    def is_top_level_header(cursor: int) -> bool:
        return (not section_body_mask[cursor]) and bool(re.match(r"^##\s+", section_body_lines[cursor]))

    blocks: list[RequirementBlock] = []
    cursor = 0
    preamble_lines: list[str] = []
    while cursor < len(section_body_lines) and not is_requirement_header(cursor):
        preamble_lines.append(section_body_lines[cursor])
        cursor += 1

    while cursor < len(section_body_lines):
        if not is_requirement_header(cursor):
            cursor += 1
            continue
        header_line_candidate = section_body_lines[cursor]
        header_match = REQUIREMENT_HEADER_REGEX.match(header_line_candidate)
        assert header_match is not None
        name = normalize_requirement_name(header_match.group(1))
        cursor += 1
        body_lines = [header_line_candidate]
        while cursor < len(section_body_lines) and not is_requirement_header(cursor) and not is_top_level_header(cursor):
            body_lines.append(section_body_lines[cursor])
            cursor += 1
        blocks.append(
            RequirementBlock(
                header_line=header_line_candidate,
                name=name,
                raw="\n".join(body_lines).rstrip(),
            )
        )

    after = "\n".join(lines[end_index:])
    preamble = "\n".join(preamble_lines).rstrip()
    return RequirementsSectionParts(
        before=(before + "\n") if before.rstrip() else before,
        header_line=header_line,
        preamble=preamble,
        body_blocks=blocks,
        after=after if after.startswith("\n") else "\n" + after,
    )


def find_frontmatter_end(lines: list[str]) -> int:
    if not lines or lines[0].rstrip() != "---":
        return 0
    saw_key = False
    saw_comment = False
    for i in range(1, len(lines)):
        line = lines[i]
        if re.match(r"^#{2,6}(?:\s|$)", line) or REQUIREMENT_HEADER_REGEX.match(line):
            return 0
        if line.rstrip() == "---":
            return i + 1 if saw_key or not saw_comment else 0
        if saw_key or not line.strip():
            continue
        if line.lstrip().startswith("#"):
            saw_comment = True
            continue
        if not FRONTMATTER_KEY_REGEX.match(line):
            return 0
        saw_key = True
    return 0


def mask_html_comments(lines: list[str], fence_mask: list[bool]) -> list[str]:
    comments = "\n".join("" if fence_mask[i] else line for i, line in enumerate(lines))
    comments = re.sub(r"<!--[\s\S]*?(?:--!?>|$)", lambda m: re.sub(r"[^\n]", " ", m.group(0)), comments)
    comment_lines = comments.split("\n")
    return [lines[i] if fence_mask[i] else comment_lines[i] for i in range(len(lines))]


@dataclass
class _SectionBody:
    lines: list[str]
    fence_mask: list[bool]
    body_start_line: int


@dataclass
class _DeltaSection:
    title: str
    body: _SectionBody


def split_top_level_sections(lines: list[str], fence_mask: list[bool]) -> list[_DeltaSection]:
    indices: list[tuple[str, int]] = []
    for i, line in enumerate(lines):
        if fence_mask[i]:
            continue
        match = re.match(r"^(##)\s+(.+)$", line)
        if match:
            indices.append((strip_closing_sequence(match.group(2)), i))
    sections: list[_DeltaSection] = []
    for i, (title, index) in enumerate(indices):
        end = indices[i + 1][1] if i + 1 < len(indices) else len(lines)
        sections.append(
            _DeltaSection(
                title=title,
                body=_SectionBody(
                    lines=lines[index + 1 : end],
                    fence_mask=fence_mask[index + 1 : end],
                    body_start_line=index + 2,
                ),
            )
        )
    return sections


def get_sections_case_insensitive(sections: list[_DeltaSection], desired: str) -> tuple[str, list[_SectionBody], bool]:
    target = desired.lower()
    matches = [section for section in sections if section.title.lower() == target]
    if not matches:
        return desired, [], False
    return matches[0].title, [section.body for section in matches], True


def parse_requirement_blocks_from_section(
    section_body: _SectionBody,
    skipped: dict[str, Any] | None = None,
) -> list[RequirementBlock]:
    lines = section_body.lines
    fence_mask = section_body.fence_mask
    if not lines:
        return []

    def is_requirement_header(i: int) -> bool:
        return (not fence_mask[i]) and bool(REQUIREMENT_HEADER_REGEX.match(lines[i]))

    def is_top_level_header(i: int) -> bool:
        return (not fence_mask[i]) and bool(re.match(r"^##\s+", lines[i]))

    def record_if_skipped(index: int) -> None:
        if not skipped or fence_mask[index]:
            return
        h3 = re.match(r"^###\s+(.+?)\s*$", lines[index])
        if h3 and not REQUIREMENT_HEADER_REGEX.match(lines[index]):
            skipped["sink"].append(
                SkippedHeader(
                    header=h3.group(1).strip(),
                    section=skipped["section"],
                    line=skipped["body_start_line"] + index,
                )
            )

    blocks: list[RequirementBlock] = []
    i = 0
    while i < len(lines):
        while i < len(lines) and not is_requirement_header(i):
            record_if_skipped(i)
            i += 1
        if i >= len(lines):
            break
        header_line = lines[i]
        match = REQUIREMENT_HEADER_REGEX.match(header_line)
        if not match:
            i += 1
            continue
        name = normalize_requirement_name(match.group(1))
        buf = [header_line]
        i += 1
        while i < len(lines) and not is_requirement_header(i) and not is_top_level_header(i):
            record_if_skipped(i)
            buf.append(lines[i])
            i += 1
        blocks.append(RequirementBlock(header_line=header_line, name=name, raw="\n".join(buf).rstrip()))
    return blocks


def parse_removed_names(section_body: _SectionBody) -> list[str]:
    names: list[str] = []
    for i, line in enumerate(section_body.lines):
        if section_body.fence_mask[i]:
            continue
        match = REQUIREMENT_HEADER_REGEX.match(line)
        if match:
            names.append(normalize_requirement_name(match.group(1)))
            continue
        bullet = re.match(r"^\s*[-*+]\s*`?###\s*Requirement:\s*(.+?)`?\s*$", line)
        if bullet:
            names.append(normalize_requirement_name(bullet.group(1)))
    return names


def parse_renamed_pairs(section_body: _SectionBody, unpaired: list[UnpairedRename] | None = None) -> list[dict[str, str]]:
    pairs: list[dict[str, str]] = []
    pending: dict[str, Any] | None = None

    def drop(side: str, name: str, line: int) -> None:
        if unpaired is not None:
            unpaired.append(UnpairedRename(side=side, name=name, line=line))

    for i, line in enumerate(section_body.lines):
        if section_body.fence_mask[i]:
            continue
        from_match = re.match(r"^\s*[-*+]?\s*FROM:\s*`?###\s*Requirement:\s*(.+?)`?\s*$", line)
        to_match = re.match(r"^\s*[-*+]?\s*TO:\s*`?###\s*Requirement:\s*(.+?)`?\s*$", line)
        if from_match:
            if pending:
                drop("FROM", pending["name"], pending["line"])
            pending = {
                "name": normalize_requirement_name(from_match.group(1)),
                "line": section_body.body_start_line + i,
            }
        elif to_match:
            to = normalize_requirement_name(to_match.group(1))
            if not pending:
                drop("TO", to, section_body.body_start_line + i)
                continue
            pairs.append({"from": pending["name"], "to": to})
            pending = None
    if pending:
        drop("FROM", pending["name"], pending["line"])
    return pairs


def is_unrecognized_delta_section(section: str | None) -> bool:
    return (
        section is not None
        and bool(re.search(r"\brequirements?$", section, re.I))
        and section.lower() not in DELTA_SECTION_TITLES
    )


def find_orphaned_requirements(lines: list[str], fence_mask: list[bool]) -> list[OrphanedRequirement]:
    orphans: list[OrphanedRequirement] = []
    masked = mask_html_comments(lines, fence_mask)
    section: str | None = None
    for i, line in enumerate(lines):
        if fence_mask[i]:
            continue
        section_match = re.match(r"^(##)\s+(.+)$", line)
        if section_match:
            section = strip_closing_sequence(section_match.group(2))
            continue
        if section is not None and section.lower() in DELTA_SECTION_TITLES:
            continue
        header = REQUIREMENT_HEADER_REGEX.match(masked[i])
        if header:
            orphans.append(
                OrphanedRequirement(
                    name=normalize_requirement_name(header.group(1)),
                    section=section,
                    line=i + 1,
                )
            )
    return orphans


def describe_unapplied_content(content: UnappliedContent, sentence_start: bool = False) -> str:
    if content.section is None:
        text = 'text above the first "## " section'
    elif content.section.lower() in DELTA_SECTION_TITLES:
        text = f'text before the first requirement in "## {content.section}"'
    else:
        text = f'section "## {content.section}"'
    return text[0].upper() + text[1:] if sentence_start else text


def find_unapplied_content(lines: list[str], fence_mask: list[bool]) -> list[UnappliedContent]:
    masked = mask_html_comments(lines, fence_mask)
    sections = split_top_level_sections(lines, fence_mask)

    def first_text(start: int, end: int, skip: re.Pattern[str] | None = None) -> int:
        for i in range(start, end):
            if masked[i].strip() and not (skip and skip.match(masked[i])):
                return i
        return -1

    found: list[UnappliedContent] = []
    preamble_end = sections[0].body.body_start_line - 2 if sections else len(lines)
    preamble = first_text(0, preamble_end, re.compile(r"^#\s"))
    if preamble != -1:
        found.append(UnappliedContent(section=None, line=preamble + 1))
    for section in sections:
        folded = section.title.lower()
        start = section.body.body_start_line - 1
        if folded in {"added requirements", "modified requirements"}:
            block = next(
                (
                    i
                    for i, line in enumerate(section.body.lines)
                    if not section.body.fence_mask[i] and REQUIREMENT_HEADER_REGEX.match(line)
                ),
                -1,
            )
            first = first_text(
                start,
                start + (len(section.body.lines) if block == -1 else block),
                re.compile(r"^###\s"),
            )
            if first != -1:
                found.append(UnappliedContent(section=section.title, line=first + 1))
        elif folded not in DELTA_SECTION_TITLES:
            if folded == "purpose" and masked[start - 1].strip():
                continue
            if first_text(start, start + len(section.body.lines)) != -1:
                found.append(UnappliedContent(section=section.title, line=start))
    return found


def parse_delta_spec(content: str) -> DeltaPlan:
    normalized = normalize_content(content)
    lines = normalized.split("\n")
    frontmatter_end = find_frontmatter_end(lines)
    for i in range(frontmatter_end):
        lines[i] = ""
    fence_mask = build_code_fence_mask(lines)
    sections = split_top_level_sections(lines, fence_mask)
    added_title, added_bodies, added_found = get_sections_case_insensitive(sections, "ADDED Requirements")
    modified_title, modified_bodies, modified_found = get_sections_case_insensitive(sections, "MODIFIED Requirements")
    removed_title, removed_bodies, removed_found = get_sections_case_insensitive(sections, "REMOVED Requirements")
    renamed_title, renamed_bodies, renamed_found = get_sections_case_insensitive(sections, "RENAMED Requirements")
    skipped_headers: list[SkippedHeader] = []
    added = [
        block
        for body in added_bodies
        for block in parse_requirement_blocks_from_section(
            body, {"section": added_title, "body_start_line": body.body_start_line, "sink": skipped_headers}
        )
    ]
    modified = [
        block
        for body in modified_bodies
        for block in parse_requirement_blocks_from_section(
            body, {"section": modified_title, "body_start_line": body.body_start_line, "sink": skipped_headers}
        )
    ]
    removed_names = [name for body in removed_bodies for name in parse_removed_names(body)]
    removed_blocks = [block for body in removed_bodies for block in parse_requirement_blocks_from_section(body)]
    unpaired: list[UnpairedRename] = []
    renamed_pairs = [pair for body in renamed_bodies for pair in parse_renamed_pairs(body, unpaired)]
    unpaired.sort(key=lambda item: item.line)
    skipped_headers.sort(key=lambda item: item.line)
    return DeltaPlan(
        added=added,
        modified=modified,
        removed=removed_names,
        removed_blocks=removed_blocks,
        renamed=renamed_pairs,
        unpaired_renames=unpaired,
        orphaned_requirements=find_orphaned_requirements(lines, fence_mask),
        unapplied_content=find_unapplied_content(lines, fence_mask),
        has_frontmatter=frontmatter_end > 0,
        skipped_headers=skipped_headers,
        section_presence={
            "added": added_found,
            "modified": modified_found,
            "removed": removed_found,
            "renamed": renamed_found,
        },
    )


@dataclass
class ScenarioBlock:
    name: str
    raw: str


def parse_scenario_blocks(requirement_raw: str) -> list[ScenarioBlock]:
    lines = normalize_content(requirement_raw).split("\n")
    mask = build_code_fence_mask(lines)
    scenarios: list[ScenarioBlock] = []
    index = 0
    while index < len(lines):
        if mask[index] or not SCENARIO_HEADER.match(lines[index]):
            index += 1
            continue
        start = index
        name = scenario_name_from_header_text(SCENARIO_HEADER.sub("", lines[index]))
        index += 1
        while index < len(lines) and (mask[index] or not SCENARIO_HEADER.match(lines[index])):
            index += 1
        scenarios.append(ScenarioBlock(name=name, raw="\n".join(lines[start:index]).rstrip()))
    return scenarios


def diff_scenario_names(current: RequirementBlock, incoming: RequirementBlock) -> dict[str, Any]:
    current_names = [scenario.name for scenario in parse_scenario_blocks(current.raw)]
    incoming_names = [scenario.name for scenario in parse_scenario_blocks(incoming.raw)]

    def unmatched(names: list[str], against: list[str]) -> list[str]:
        remaining: dict[str, int] = {}
        for name in against:
            remaining[name] = remaining.get(name, 0) + 1
        out: list[str] = []
        for name in names:
            left = remaining.get(name, 0)
            if left > 0:
                remaining[name] = left - 1
            else:
                out.append(name)
        return out

    return {
        "missing": unmatched(current_names, incoming_names),
        "added": unmatched(incoming_names, current_names),
        "currentCount": len(current_names),
        "incomingCount": len(incoming_names),
    }


def describe_scenario_balance(diff: dict[str, Any]) -> str:
    def count(value: int) -> str:
        return f"{value} {'scenario' if value == 1 else 'scenarios'}"

    scale = f"The modified block has {count(diff['incomingCount'])}; the current spec has {count(diff['currentCount'])}."
    if not diff["added"]:
        return f"{scale} It adds none."
    listed = ", ".join(f'"{name}"' for name in diff["added"][:3])
    rest = len(diff["added"]) - 3
    names = f"{listed} and {rest} more" if rest > 0 else listed
    return f"{scale} It adds {count(len(diff['added']))} not in the current spec: {names}."


@dataclass
class MainSpecStructureIssue:
    kind: str
    line: int
    header: str
    message: str


def find_main_spec_structure_issues(content: str) -> list[MainSpecStructureIssue]:
    normalized = normalize_content(content)
    lines = normalized.split("\n")
    mask = build_code_fence_mask(lines)
    stripped = ["" if mask[i] else line for i, line in enumerate(lines)]
    issues: list[MainSpecStructureIssue] = []
    requirement_lines: dict[str, int] = {}
    requirements_header_index = next(
        (i for i, line in enumerate(stripped) if REQUIREMENTS_SECTION_HEADER_REGEX.match(line)),
        -1,
    )
    requirements_end_index = len(stripped)
    if requirements_header_index != -1:
        for i in range(requirements_header_index + 1, len(stripped)):
            if re.match(r"^##\s+", stripped[i]):
                requirements_end_index = i
                break
    delta_header = re.compile(r"^##\s+(ADDED|MODIFIED|REMOVED|RENAMED)\s+Requirements(?:[ \t]+#+)?\s*$", re.I)
    requirement_header = re.compile(r"^###\s*Requirement:\s*(.+)\s*$", re.I)
    for i, line in enumerate(stripped):
        trimmed = line.strip()
        if not trimmed:
            continue
        if delta_header.match(line):
            issues.append(
                MainSpecStructureIssue(
                    kind="delta-header",
                    line=i + 1,
                    header=trimmed,
                    message=(
                        f'Main spec contains delta header "{trimmed}". '
                        "Delta headers are only valid inside openspec/changes/<name>/specs/<capability-path>/spec.md "
                        "and truncate the parsed ## Requirements section."
                    ),
                )
            )
            continue
        match = requirement_header.match(line)
        if not match:
            continue
        inside = requirements_header_index != -1 and requirements_header_index < i < requirements_end_index
        if not inside:
            issues.append(
                MainSpecStructureIssue(
                    kind="requirement-outside-requirements",
                    line=i + 1,
                    header=trimmed,
                    message=(
                        f'Requirement header "{trimmed}" appears outside the main ## Requirements section. '
                        "Main specs only parse requirements inside that section, so this requirement is currently invisible to validate, list, and archive."
                    ),
                )
            )
            continue
        name = normalize_requirement_name(match.group(1))
        previous = requirement_lines.get(name)
        if previous is not None:
            issues.append(
                MainSpecStructureIssue(
                    kind="duplicate-requirement",
                    line=i + 1,
                    header=trimmed,
                    message=(
                        f'Requirement header "{trimmed}" duplicates the requirement declared on line {previous}. '
                        "Requirement names must be unique so spec updates cannot discard one block while updating another."
                    ),
                )
            )
        else:
            requirement_lines[name] = i + 1
    return issues


def requirement_to_json(requirement: Requirement) -> dict[str, Any]:
    return {
        "name": requirement.name,
        "text": requirement.text,
        "scenarios": requirement.scenarios,
    }


def parse_change_with_deltas(proposal_content: str, change_dir: str) -> dict[str, Any]:
    from pathlib import Path

    from _openspec.discovery import discover_spec_files

    parser = MarkdownParser(proposal_content)
    change = parser.parse_change(Path(change_dir).name)
    spec_files = discover_spec_files(Path(change_dir) / "specs")
    spec_deltas: list[dict[str, Any]] = []
    has_delta_sections = False
    for spec in spec_files:
        try:
            content = Path(spec["specFile"]).read_text(encoding="utf-8")
        except OSError:
            continue
        plan = parse_delta_spec(content)
        if any(plan.section_presence.values()):
            has_delta_sections = True
        spec_deltas.extend(_deltas_from_plan(spec["id"], plan, parser))
    if has_delta_sections:
        change["deltas"] = spec_deltas
    return change


def _requirement_from_block(block: RequirementBlock, parser: MarkdownParser) -> dict[str, Any]:
    header_line, *body = block.raw.split("\n")
    title = re.sub(r"^###\s*", "", header_line).strip()
    sections = MarkdownParser("\n".join([f"### {title}", *body])).parse_sections()
    filtered = Section(
        level=2,
        title="",
        content="",
        children=[child for child in sections if re.match(r"^Requirement:\s*\S", child.title.strip(), re.I)],
    )
    parsed = parser.parse_requirements(filtered)
    if parsed:
        return requirement_to_json(parsed[0])
    return {"name": block.name, "text": block.name, "scenarios": []}


def _deltas_from_plan(spec_name: str, plan: DeltaPlan, parser: MarkdownParser) -> list[dict[str, Any]]:
    deltas: list[dict[str, Any]] = []
    for block in plan.added:
        req = _requirement_from_block(block, parser)
        deltas.append(
            {
                "spec": spec_name,
                "operation": "ADDED",
                "description": f"Add requirement: {req['text']}",
                "requirement": req,
                "requirements": [req],
            }
        )
    for block in plan.modified:
        req = _requirement_from_block(block, parser)
        deltas.append(
            {
                "spec": spec_name,
                "operation": "MODIFIED",
                "description": f"Modify requirement: {req['text']}",
                "requirement": req,
                "requirements": [req],
            }
        )
    remaining_blocks = list(plan.removed_blocks)
    for name in plan.removed:
        index = next((i for i, block in enumerate(remaining_blocks) if block.name == name), -1)
        if index == -1:
            block = RequirementBlock(header_line=f"### Requirement: {name}", name=name, raw=f"### Requirement: {name}")
        else:
            block = remaining_blocks.pop(index)
        req = _requirement_from_block(block, parser)
        deltas.append(
            {
                "spec": spec_name,
                "operation": "REMOVED",
                "description": f"Remove requirement: {req['text']}",
                "requirement": req,
                "requirements": [req],
            }
        )
    for rename in plan.renamed:
        deltas.append(
            {
                "spec": spec_name,
                "operation": "RENAMED",
                "description": f'Rename requirement from "{rename["from"]}" to "{rename["to"]}"',
                "rename": rename,
            }
        )
    return deltas

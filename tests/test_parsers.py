from _openspec.parsers import MarkdownParser, extract_requirements_section, parse_delta_spec


SPEC = """# Auth Specification

## Purpose
This capability covers user authentication.

## Requirements

### Requirement: User can sign in
The system SHALL allow a registered user to sign in.

#### Scenario: Successful sign in
- **WHEN** a registered user submits valid credentials
- **THEN** the system creates a session
"""

DELTA = """## ADDED Requirements

### Requirement: User can export data
The system SHALL allow users to export their data in CSV format.

#### Scenario: Successful export
- **WHEN** user clicks Export
- **THEN** system downloads a CSV file

## MODIFIED Requirements

### Requirement: User can sign in
The system SHALL allow a registered user to sign in with email and password.

#### Scenario: Successful sign in
- **WHEN** a registered user submits valid credentials
- **THEN** the system creates a session

## REMOVED Requirements

### Requirement: Legacy export
**Reason**: Replaced
**Migration**: Use the new export

## RENAMED Requirements

- FROM: `### Requirement: Old name`
- TO: `### Requirement: New name`
"""


def test_parse_spec_requirements_and_scenarios():
    spec = MarkdownParser(SPEC).parse_spec("auth")
    assert spec.overview.startswith("This capability covers")
    assert len(spec.requirements) == 1
    assert spec.requirements[0].name == "User can sign in"
    assert "SHALL" in spec.requirements[0].text
    assert spec.requirements[0].scenarios[0]["name"] == "Successful sign in"


def test_parse_delta_operations():
    plan = parse_delta_spec(DELTA)
    assert [block.name for block in plan.added] == ["User can export data"]
    assert [block.name for block in plan.modified] == ["User can sign in"]
    assert plan.removed == ["Legacy export"]
    assert plan.renamed == [{"from": "Old name", "to": "New name"}]
    assert plan.section_presence == {"added": True, "modified": True, "removed": True, "renamed": True}


def test_requirement_headers_inside_fences_are_ignored():
    content = """## ADDED Requirements

```
### Requirement: Not a real requirement
The system SHALL ignore fenced headers.
```

### Requirement: Real requirement
The system SHALL keep this requirement.

#### Scenario: Works
- **WHEN** the parser runs
- **THEN** only the real requirement is returned
"""
    plan = parse_delta_spec(content)
    assert [block.name for block in plan.added] == ["Real requirement"]


def test_extract_requirements_section_preserves_order():
    parts = extract_requirements_section(SPEC)
    assert [block.name for block in parts.body_blocks] == ["User can sign in"]
    assert parts.header_line.startswith("## Requirements")


def test_removed_bullet_syntax():
    plan = parse_delta_spec("## REMOVED Requirements\n\n- `### Requirement: Legacy export`\n")
    assert plan.removed == ["Legacy export"]

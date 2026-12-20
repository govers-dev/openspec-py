from pathlib import Path

from _openspec.merge import build_updated_spec, find_spec_updates


MAIN = """# Auth Specification

## Purpose
This capability covers user authentication and session handling for the product.

## Requirements

### Requirement: User can sign in
The system SHALL allow a registered user to sign in with email and password.

#### Scenario: Successful sign in
- **WHEN** a registered user submits valid credentials
- **THEN** the system creates a session

### Requirement: Legacy export
The system SHALL export data as XML.

#### Scenario: XML export
- **WHEN** a user exports data
- **THEN** the system writes an XML file
"""


def _write_change(tmp_path: Path, delta: str, existing: str | None = MAIN) -> tuple[Path, Path]:
    change = tmp_path / "change"
    delta_path = change / "specs" / "auth" / "spec.md"
    delta_path.parent.mkdir(parents=True)
    delta_path.write_text(delta, encoding="utf-8")
    specs = tmp_path / "specs"
    if existing is not None:
        target = specs / "auth" / "spec.md"
        target.parent.mkdir(parents=True)
        target.write_text(existing, encoding="utf-8")
    return change, specs


def _apply(tmp_path: Path, delta: str, existing: str | None = MAIN) -> str:
    change, specs = _write_change(tmp_path, delta, existing)
    update = find_spec_updates(change, specs)[0]
    return build_updated_spec(update, "change")["rebuilt"]


def test_added_requirement(tmp_path: Path):
    rebuilt = _apply(
        tmp_path,
        """## ADDED Requirements

### Requirement: User can sign out
The system SHALL allow a signed-in user to sign out.

#### Scenario: Successful sign out
- **WHEN** a signed-in user signs out
- **THEN** the session is cleared
""",
    )
    assert "### Requirement: User can sign out" in rebuilt
    assert "### Requirement: User can sign in" in rebuilt


def test_modified_requirement(tmp_path: Path):
    rebuilt = _apply(
        tmp_path,
        """## MODIFIED Requirements

### Requirement: User can sign in
The system SHALL allow a registered user to sign in with email, password, and MFA.

#### Scenario: Successful sign in
- **WHEN** a registered user submits valid credentials
- **THEN** the system creates a session
""",
    )
    assert "MFA" in rebuilt
    assert "email and password." not in rebuilt


def test_removed_requirement(tmp_path: Path):
    rebuilt = _apply(
        tmp_path,
        """## REMOVED Requirements

### Requirement: Legacy export
**Reason**: Replaced
**Migration**: Use CSV export
""",
    )
    assert "### Requirement: Legacy export" not in rebuilt
    assert "### Requirement: User can sign in" in rebuilt


def test_renamed_requirement(tmp_path: Path):
    rebuilt = _apply(
        tmp_path,
        """## RENAMED Requirements

- FROM: `### Requirement: User can sign in`
- TO: `### Requirement: User can authenticate`
""",
    )
    assert "### Requirement: User can authenticate" in rebuilt
    assert "### Requirement: User can sign in" not in rebuilt


def test_new_spec_from_added_delta(tmp_path: Path):
    rebuilt = _apply(
        tmp_path,
        """## Purpose
This capability covers user authentication and session handling for the product.

## ADDED Requirements

### Requirement: User can sign in
The system SHALL allow a registered user to sign in with email and password.

#### Scenario: Successful sign in
- **WHEN** a registered user submits valid credentials
- **THEN** the system creates a session
""",
        existing=None,
    )
    assert "## Purpose" in rebuilt
    assert "session handling" in rebuilt
    assert "### Requirement: User can sign in" in rebuilt


def test_apply_order_rename_then_modify(tmp_path: Path):
    rebuilt = _apply(
        tmp_path,
        """## RENAMED Requirements

- FROM: `### Requirement: User can sign in`
- TO: `### Requirement: User can authenticate`

## MODIFIED Requirements

### Requirement: User can authenticate
The system SHALL allow a registered user to authenticate with email and password.

#### Scenario: Successful sign in
- **WHEN** a registered user submits valid credentials
- **THEN** the system creates a session
""",
    )
    assert "### Requirement: User can authenticate" in rebuilt
    assert "authenticate with email" in rebuilt

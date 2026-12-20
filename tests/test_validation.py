from pathlib import Path

from _openspec.validation import validate_change_delta_specs, validate_spec_content
from tests.conftest import VALID_DELTA, VALID_SPEC


def test_valid_spec_passes():
    report = validate_spec_content("auth", VALID_SPEC)
    assert report["valid"] is True
    assert report["summary"]["errors"] == 0


def test_invalid_spec_missing_sections():
    report = validate_spec_content("auth", "# Auth\n\nNo sections here.\n")
    assert report["valid"] is False
    assert any(issue["level"] == "ERROR" for issue in report["issues"])


def test_strict_spec_fails_on_warnings():
    brief = """# Auth Specification

## Purpose
Too short.

## Requirements

### Requirement: User can sign in
The system SHALL allow a registered user to sign in.

#### Scenario: Successful sign in
- **WHEN** a registered user submits valid credentials
- **THEN** the system creates a session
"""
    normal = validate_spec_content("auth", brief, strict=False)
    strict = validate_spec_content("auth", brief, strict=True)
    assert normal["valid"] is True
    assert any(issue["level"] == "WARNING" for issue in normal["issues"])
    assert strict["valid"] is False


def test_valid_delta_change(tmp_path: Path):
    change = tmp_path / "add-auth"
    spec = change / "specs" / "auth" / "spec.md"
    spec.parent.mkdir(parents=True)
    spec.write_text(VALID_DELTA, encoding="utf-8")
    (change / ".openspec.yaml").write_text("schema: spec-driven\ncreated: 2026-12-19\n", encoding="utf-8")
    report = validate_change_delta_specs(change)
    assert report["valid"] is True


def test_invalid_delta_missing_scenario(tmp_path: Path):
    change = tmp_path / "add-auth"
    spec = change / "specs" / "auth" / "spec.md"
    spec.parent.mkdir(parents=True)
    spec.write_text(
        "## ADDED Requirements\n\n### Requirement: User can sign in\nThe system SHALL allow sign in.\n",
        encoding="utf-8",
    )
    report = validate_change_delta_specs(change)
    assert report["valid"] is False
    assert any("scenario" in issue["message"].lower() for issue in report["issues"])


def test_zero_delta_change_is_rejected(tmp_path: Path):
    change = tmp_path / "docs-only"
    change.mkdir()
    (change / ".openspec.yaml").write_text("schema: spec-driven\n", encoding="utf-8")
    report = validate_change_delta_specs(change)
    assert report["valid"] is False
    assert any("at least one delta" in issue["message"] for issue in report["issues"])


def test_skip_specs_accepts_zero_deltas(tmp_path: Path):
    change = tmp_path / "docs-only"
    change.mkdir()
    (change / ".openspec.yaml").write_text("schema: spec-driven\nskip_specs: true\n", encoding="utf-8")
    report = validate_change_delta_specs(change)
    assert report["valid"] is True
    assert any(issue["level"] == "INFO" for issue in report["issues"])

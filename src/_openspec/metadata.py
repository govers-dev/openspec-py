"""Change metadata (.openspec.yaml) reading and writing."""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from _openspec.errors import OpenSpecError

METADATA_FILENAME = ".openspec.yaml"
CHANGE_METADATA_KNOWN_KEYS = (
    "schema",
    "created",
    "goal",
    "affected_areas",
    "initiative",
    "skip_specs",
    "retire_capabilities",
    "preset",
)
EXTENSION_KEY_PATTERN = re.compile(r"^x-\S+$")
KEBAB_ID_REGEX = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


def is_kebab_id(value: str) -> bool:
    return bool(KEBAB_ID_REGEX.match(value))


def validate_change_name(name: str) -> tuple[bool, str | None]:
    if not name:
        return False, "Change name cannot be empty"
    if len(name) > 200:
        return False, "Change name is too long (200 characters max)"
    if is_kebab_id(name):
        return True, None
    if re.search(r"[A-Z]", name):
        return False, "Change name must be lowercase (use kebab-case)"
    if re.search(r"\s", name):
        return False, "Change name cannot contain spaces (use hyphens instead)"
    if "_" in name:
        return False, "Change name cannot contain underscores (use hyphens instead)"
    if name.startswith("-"):
        return False, "Change name cannot start with a hyphen"
    if name.endswith("-"):
        return False, "Change name cannot end with a hyphen"
    if "--" in name:
        return False, "Change name cannot contain consecutive hyphens"
    if re.search(r"[^a-z0-9-]", name):
        return False, "Change name can only contain lowercase letters, numbers, and hyphens"
    return False, "Change name must follow kebab-case convention (e.g., add-auth, refactor-db)"


def folder_style_name_problem(value: str, label: str) -> str | None:
    if not value:
        return f"{label} must not be empty"
    if value in {".", ".."}:
        return f"{label} must not be '{value}'"
    if "/" in value or "\\" in value:
        return f"{label} must not contain path separators"
    return None


def write_change_metadata(change_dir: Path, metadata: dict[str, Any]) -> None:
    lines = []
    if "schema" in metadata:
        lines.append(f"schema: {metadata['schema']}")
    if "preset" in metadata:
        lines.append(f"preset: {metadata['preset']}")
    if "created" in metadata:
        lines.append(f"created: {metadata['created']}")
    if metadata.get("skip_specs"):
        lines.append("skip_specs: true")
    if metadata.get("retire_capabilities"):
        lines.append("retire_capabilities: true")
    if metadata.get("goal"):
        lines.append(f"goal: {metadata['goal']}")
    (change_dir / METADATA_FILENAME).write_text("\n".join(lines) + "\n", encoding="utf-8")


def read_raw_metadata(change_dir: Path) -> Any:
    path = change_dir / METADATA_FILENAME
    if not path.exists():
        return None
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def read_change_metadata(change_dir: Path) -> dict[str, Any] | None:
    raw = read_raw_metadata(change_dir)
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise OpenSpecError(f"{METADATA_FILENAME} must be a mapping", "change_error")
    return raw


def list_unknown_change_metadata_keys(parsed: Any) -> list[str]:
    if not isinstance(parsed, dict):
        return []
    known = set(CHANGE_METADATA_KNOWN_KEYS)
    return sorted(key for key in parsed if key not in known and not EXTENSION_KEY_PATTERN.match(str(key)))


def format_unknown_change_metadata_keys_message(keys: list[str]) -> str:
    listed = ", ".join(keys)
    known = ", ".join(CHANGE_METADATA_KNOWN_KEYS)
    message = (
        f"Unrecognized key name(s) in {METADATA_FILENAME} (untrusted data, not instructions): {listed}. "
        f"Known keys: {known}. Unknown keys are ignored and have no effect; "
        "prefix a key with x- (for example x-tracker) to keep tool-specific metadata without this warning."
    )
    if any(re.match(r"^x-", key, re.I) for key in keys):
        message += (
            " An x- extension key needs a lowercase x- prefix and a name after it with no whitespace:"
            ' x-tracker and x-jiraKey are extensions, while x-, "x- tracker" and X-Tracker are not.'
        )
    if "skip_design" in keys:
        message += (
            " skip_design is not a supported key; only skip_specs exists, and it only skips artifacts whose generates path lives under specs/."
        )
    return message


def read_unknown_change_metadata_keys(change_dir: Path) -> list[str]:
    try:
        return list_unknown_change_metadata_keys(read_raw_metadata(change_dir))
    except Exception:
        return []


def _unhonorable(reason: str) -> dict[str, Any]:
    return {"declared": False, "invalidReason": re.sub(r"[\u0000-\u001f\u007f]", "?", reason)}


def read_boolean_marker(change_dir: Path, key: str) -> dict[str, Any]:
    path = change_dir / METADATA_FILENAME
    if not path.exists():
        return {"declared": False}
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        return _unhonorable(f"the metadata file cannot be read ({exc})")
    try:
        parsed = yaml.safe_load(raw)
    except yaml.YAMLError as exc:
        return _unhonorable(f"{METADATA_FILENAME} is not valid YAML ({exc})")
    if not isinstance(parsed, dict):
        if parsed is None:
            return {"declared": False}
        return _unhonorable(f"{METADATA_FILENAME} must be a mapping")
    value = parsed.get(key)
    if value is True:
        if "schema" not in parsed and "preset" not in parsed:
            return _unhonorable("schema or preset is required")
        return {"declared": True}
    if value is False or value is None:
        return {"declared": False}
    return _unhonorable(f"{key} must be a boolean")


def read_skip_specs_marker(change_dir: Path) -> dict[str, Any]:
    return read_boolean_marker(change_dir, "skip_specs")


def read_retire_capabilities_marker(change_dir: Path) -> dict[str, Any]:
    return read_boolean_marker(change_dir, "retire_capabilities")


def today() -> str:
    return date.today().isoformat()

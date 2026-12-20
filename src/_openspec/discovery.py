"""Discover specs, changes, and unread delta files."""

from __future__ import annotations

from pathlib import Path

from _openspec.parsers import parse_delta_spec


def discover_spec_files(specs_root: Path) -> list[dict[str, str]]:
    results: list[dict[str, str]] = []

    def walk(directory: Path, segments: list[str]) -> None:
        try:
            entries = list(directory.iterdir())
        except FileNotFoundError:
            return
        for entry in entries:
            if entry.name.startswith("."):
                continue
            if entry.is_dir() and not entry.is_symlink():
                walk(entry, [*segments, entry.name])
            elif entry.name == "spec.md" and segments:
                if entry.is_file() or (entry.is_symlink() and entry.exists() and entry.is_file()):
                    results.append({"id": "/".join(segments), "specFile": str(entry)})

    if specs_root.exists():
        walk(specs_root, [])
    return sorted(results, key=lambda item: item["id"])


def find_unread_delta_files(specs_root: Path) -> list[dict[str, str]]:
    results: list[dict[str, str]] = []

    def walk(directory: Path, segments: list[str]) -> None:
        try:
            entries = list(directory.iterdir())
        except FileNotFoundError:
            return
        except NotADirectoryError:
            return
        for entry in entries:
            if entry.name.startswith("."):
                continue
            if entry.is_dir() and not entry.is_symlink():
                walk(entry, [*segments, entry.name])
                continue
            if entry.name == "spec.md" or not entry.name.lower().endswith(".md"):
                continue
            if not (entry.is_file() or entry.is_symlink()):
                continue
            try:
                if entry.is_symlink() and not entry.is_file():
                    continue
                content = entry.read_text(encoding="utf-8")
            except FileNotFoundError:
                continue
            if not any(parse_delta_spec(content).section_presence.values()):
                continue
            capability = "/".join(segments) if segments else entry.name[: -len(".md")]
            results.append(
                {
                    "path": "/".join([*segments, entry.name]),
                    "expected": f"{capability}/spec.md",
                }
            )

    if specs_root.exists():
        walk(specs_root, [])
    return sorted(results, key=lambda item: item["path"])


def has_any_file_under(directory: Path) -> bool:
    try:
        entries = list(directory.iterdir())
    except FileNotFoundError:
        return False
    for entry in entries:
        if entry.name.startswith("."):
            continue
        if entry.is_file() or entry.is_symlink():
            return True
        if entry.is_dir() and has_any_file_under(entry):
            return True
    return False


def list_active_changes(changes_dir: Path) -> list[str]:
    if not changes_dir.is_dir():
        return []
    names = []
    for entry in changes_dir.iterdir():
        if entry.is_dir() and entry.name != "archive" and not entry.name.startswith("."):
            names.append(entry.name)
    return names


def find_nested_changes(changes_dir: Path, names: list[str] | None = None) -> list[dict]:
    findings = []
    candidates = names if names is not None else list_active_changes(changes_dir)
    for name in candidates:
        nested = find_nested_changes_in(changes_dir, name)
        if nested:
            findings.append(nested)
    return findings


def find_nested_changes_in(changes_dir: Path, name: str) -> dict | None:
    folder = changes_dir / name
    if not folder.is_dir():
        return None
    nested: list[str] = []
    for entry in folder.iterdir():
        if not entry.is_dir() or entry.name.startswith("."):
            continue
        if (entry / ".openspec.yaml").exists() or (entry / "proposal.md").exists() or (entry / "specs").is_dir():
            nested.append(f"{name}/{entry.name}")
    if not nested:
        return None
    # A real change directory may contain specs/; only treat as namespace if it
    # itself is not a change (no metadata/proposal) and wraps change-like dirs.
    if (folder / ".openspec.yaml").exists() or (folder / "proposal.md").exists():
        return None
    nested.sort()
    return {"name": name, "nested": nested}


def describe_nested_change(finding: dict) -> str:
    listed = ", ".join(finding["nested"])
    return (
        f"'{finding['name']}' is a namespace folder wrapping change directories ({listed}). "
        "A change is always a directory directly under openspec/changes/."
    )

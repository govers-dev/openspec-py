"""Task checkbox parsing and progress."""

from __future__ import annotations

import re
from pathlib import Path

from _openspec.graph import resolve_artifact_outputs, resolve_change_schema, load_schema_from_dir

TASK_LINE_PATTERN = re.compile(
    r"^\s*(?:[-*+]|\d{1,9}[.)])\s*\[(?:\s*([^\]\s]?)\s*\](?![([])|\s+\])\s*(.*)"
)
TASK_TEXT_BREAK_PATTERN = re.compile(
    "|".join(
        [
            r"^\s*$",
            r"^\s*#{1,6}(?:\s|$)",
            r"^\s*(?:```|~~~)",
            r"^\s*>",
            r"^\s*<[!?]",
            r"^\s*(?:=+|-+)\s*$",
            r"^\s*([-*_])(?:\s*\1){2,}\s*$",
            r"^\s*(?:[-*+]|\d{1,9}[.)])(?:\s|$)",
        ]
    )
)
HARD_BREAK_PATTERN = re.compile(r"(?<!\\)(?:\\\\)*\\$")


def parse_located_task_lines(content: str) -> list[dict]:
    tasks: list[dict] = []
    current: dict | None = None
    for index, line in enumerate(content.split("\n")):
        match = TASK_LINE_PATTERN.match(line)
        if match:
            current = {
                "done": (match.group(1) or "").lower() == "x",
                "description": (match.group(2) or "").strip(),
                "line": index + 1,
            }
            tasks.append(current)
        elif current and not TASK_TEXT_BREAK_PATTERN.match(line):
            head = current["description"]
            if HARD_BREAK_PATTERN.search(head):
                head = head[:-1].rstrip()
            current["description"] = f"{head} {line.strip()}".strip() if head else line.strip()
        else:
            current = None
    return tasks


def count_tasks_from_content(content: str) -> dict[str, int]:
    tasks = parse_located_task_lines(content)
    return {"total": len(tasks), "completed": sum(1 for task in tasks if task["done"])}


def resolve_task_files_for_change(change_dir: Path, project_root: Path) -> list[Path]:
    try:
        _name, schema_dir = resolve_change_schema(change_dir, None, project_root)
        schema = load_schema_from_dir(schema_dir)
    except Exception:
        schema = None
    tracks = None
    if schema and isinstance(schema.get("apply"), dict):
        tracks = schema["apply"].get("tracks")
    if tracks:
        return [Path(path) for path in resolve_artifact_outputs(change_dir, tracks)]
    fallback = change_dir / "tasks.md"
    return [fallback] if fallback.is_file() else []


def get_task_progress_for_change(changes_dir: Path, change_name: str, project_root: Path) -> dict[str, int]:
    change_dir = changes_dir / change_name
    files = resolve_task_files_for_change(change_dir, project_root)
    total = 0
    completed = 0
    for path in files:
        try:
            progress = count_tasks_from_content(path.read_text(encoding="utf-8"))
        except OSError:
            continue
        total += progress["total"]
        completed += progress["completed"]
    return {"total": total, "completed": completed}


def format_task_status(progress: dict[str, int]) -> str:
    if progress["total"] == 0:
        return "No tasks"
    if progress["completed"] == progress["total"]:
        return "✓ Complete"
    return f"{progress['completed']}/{progress['total']} tasks"

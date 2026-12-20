"""Read-only lifecycle action lookup from _openspec/config.yaml."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

from _openspec.metadata import is_kebab_id
from _openspec.root import config_path

LIFECYCLE_HOOKS = (
    "change.create.before",
    "change.create.completed",
    "change.apply.before",
    "change.apply.completed",
    "change.archive.before",
    "change.archive.completed",
)
LIFECYCLE_MODES = ("suggest", "auto")
LIFECYCLE_KEYS = ("actions", "triggers")
ACTION_KEYS = ("instructions", "title", "description")
TRIGGER_KEYS = ("on", "action", "mode")
CUSTOM_HOOK_PREFIX = "custom."


def lifecycle_hook_problem(hook: str) -> str | None:
    if hook in LIFECYCLE_HOOKS:
        return None
    if hook.startswith(CUSTOM_HOOK_PREFIX):
        segments = hook[len(CUSTOM_HOOK_PREFIX) :].split(".")
        if segments and all(is_kebab_id(segment) for segment in segments):
            return None
        return (
            f"Invalid custom hook '{hook}': each segment after 'custom.' must be kebab-case "
            "(for example custom.security-review.completed)."
        )
    return (
        f"Unknown hook '{hook}'. Use a built-in hook ({', '.join(LIFECYCLE_HOOKS)}) "
        "or a custom hook starting with 'custom.'."
    )


def read_lifecycle_config(project_root: Path | str) -> dict[str, Any]:
    path = config_path(Path(project_root))
    if path is None:
        return {"status": "unconfigured"}
    try:
        raw_text = path.read_text(encoding="utf-8")
        parsed = yaml.safe_load(raw_text)
    except OSError as exc:
        return {"status": "invalid", "issues": [f"Could not read {path} ({exc})."], "filePath": str(path)}
    except yaml.YAMLError as exc:
        return {
            "status": "invalid",
            "issues": [f"Could not parse {path} ({str(exc).splitlines()[0]})."],
            "filePath": str(path),
        }
    if not isinstance(parsed, dict) or "lifecycle" not in parsed:
        return {"status": "unconfigured"}
    issues: list[str] = []
    lifecycle = parsed.get("lifecycle")
    config: dict[str, Any] = {"actions": {}, "triggers": []}
    if lifecycle is None or not isinstance(lifecycle, dict):
        issues.append("lifecycle must be a mapping with 'actions' and 'triggers'.")
    else:
        extra = [key for key in lifecycle if key not in LIFECYCLE_KEYS]
        if extra:
            issues.append(f"Unknown key(s) in lifecycle: {', '.join(extra)}. Supported keys: {', '.join(LIFECYCLE_KEYS)}.")
        actions = _validate_actions(lifecycle.get("actions"), issues)
        triggers = _validate_triggers(lifecycle.get("triggers"), set(actions), issues)
        config = {"actions": actions, "triggers": triggers}
    if issues:
        return {"status": "invalid", "issues": issues, "filePath": str(path)}
    return {"status": "ok", "config": config, "filePath": str(path)}


def _validate_actions(raw: Any, issues: list[str]) -> dict[str, dict[str, str]]:
    actions: dict[str, dict[str, str]] = {}
    if raw is None:
        return actions
    if not isinstance(raw, dict):
        issues.append("lifecycle.actions must be a mapping of action ids to actions.")
        return actions
    for action_id, value in raw.items():
        at = f"lifecycle.actions.{action_id}"
        if not is_kebab_id(str(action_id)):
            issues.append(
                f"Invalid action id '{action_id}': action ids must be kebab-case (for example requirements-review)."
            )
        if not isinstance(value, dict):
            issues.append(f"{at} must be a mapping with an 'instructions' field.")
            continue
        extra = [key for key in value if key not in ACTION_KEYS]
        if extra:
            issues.append(f"Unknown key(s) in {at}: {', '.join(extra)}. Supported keys: {', '.join(ACTION_KEYS)}.")
        instructions = value.get("instructions")
        if not isinstance(instructions, str) or not instructions.strip():
            issues.append(f"{at}.instructions is required and must be a non-empty string.")
        for field in ("title", "description"):
            field_value = value.get(field)
            if field_value is not None and (not isinstance(field_value, str) or not field_value.strip()):
                issues.append(f"{at}.{field} must be a non-empty string when set.")
        if isinstance(instructions, str) and instructions.strip():
            entry: dict[str, str] = {"instructions": instructions.strip()}
            if isinstance(value.get("title"), str) and value["title"].strip():
                entry["title"] = value["title"].strip()
            if isinstance(value.get("description"), str) and value["description"].strip():
                entry["description"] = value["description"].strip()
            actions[str(action_id)] = entry
    return actions


def _validate_triggers(raw: Any, action_ids: set[str], issues: list[str]) -> list[dict[str, str]]:
    triggers: list[dict[str, str]] = []
    if raw is None:
        return triggers
    if not isinstance(raw, list):
        issues.append("lifecycle.triggers must be a list of triggers.")
        return triggers
    seen: set[str] = set()
    for index, value in enumerate(raw):
        at = f"lifecycle.triggers[{index}]"
        if not isinstance(value, dict):
            issues.append(f"{at} must be a mapping with 'on', 'action', and 'mode'.")
            continue
        if "policy" in value:
            issues.append(
                f"{at} sets 'policy', which is not supported yet. Remove it: triggers support 'mode' (suggest or auto) only."
            )
        extra = [key for key in value if key not in TRIGGER_KEYS and key != "policy"]
        if extra:
            issues.append(f"Unknown key(s) in {at}: {', '.join(extra)}. Supported keys: {', '.join(TRIGGER_KEYS)}.")
        on = value.get("on")
        action = value.get("action")
        mode = value.get("mode")
        valid = True
        if not isinstance(on, str):
            issues.append(f"{at}.on is required and must be a hook name.")
            valid = False
        else:
            problem = lifecycle_hook_problem(on)
            if problem:
                issues.append(f"{at}.on: {problem}")
                valid = False
        if not isinstance(action, str):
            issues.append(f"{at}.action is required and must be an action id.")
            valid = False
        elif action not in action_ids:
            issues.append(f"{at}.action '{action}' does not match any action in lifecycle.actions.")
            valid = False
        if not isinstance(mode, str) or mode not in LIFECYCLE_MODES:
            issues.append(
                f"{at}.mode is required: use suggest or auto."
                if mode is None
                else f"{at}.mode '{mode}' is not supported: use suggest or auto."
            )
            valid = False
        if not valid:
            continue
        pair = f"{on}\0{action}"
        if pair in seen:
            issues.append(f"{at} duplicates an earlier trigger for action '{action}' on '{on}'.")
            continue
        seen.add(pair)
        triggers.append({"on": on, "action": action, "mode": mode})
    return triggers


def resolve_lifecycle_actions(config: dict[str, Any], hook: str) -> list[dict[str, Any]]:
    items = []
    for trigger in config.get("triggers") or []:
        if trigger.get("on") != hook:
            continue
        action = config["actions"][trigger["action"]]
        item = {
            "id": trigger["action"],
            "mode": trigger["mode"],
            "title": action.get("title") or trigger["action"],
            "instructions": action["instructions"],
        }
        if action.get("description"):
            item["description"] = action["description"]
        items.append(item)
    return items


def list_hooks(config: dict[str, Any]) -> list[dict[str, Any]]:
    hooks = []
    seen: list[str] = []
    for trigger in config.get("triggers") or []:
        if trigger["on"] not in seen:
            seen.append(trigger["on"])
    for hook in seen:
        hooks.append({"hook": hook, "actions": resolve_lifecycle_actions(config, hook)})
    return hooks


def to_lifecycle_error(read: dict[str, Any]) -> dict[str, Any]:
    issues = read.get("issues") or []
    count = len(issues)
    return {
        "message": (
            f"Invalid lifecycle config in {read.get('filePath')} "
            f"({count} {'problem' if count == 1 else 'problems'}). Lifecycle actions were not loaded."
        ),
        "issues": issues,
        "fix": f"Fix lifecycle: in {read.get('filePath')}, then check it with openspec lifecycle actions.",
    }


def describe_handling(operation: str, lifecycle: dict[str, Any]) -> str:
    parts: list[str] = []
    if lifecycle.get("before"):
        parts.append("Handle `before` actions once, before you change any files for this operation.")
    if lifecycle.get("completed"):
        if operation == "create":
            parts.append(
                "Handle `completed` actions once after `openspec new change` succeeds, before writing any planning artifacts."
            )
        else:
            parts.append("Handle `completed` actions once, after the operation finishes.")
    parts.append("Keep the listed order.")
    modes = {action["mode"] for action in [*(lifecycle.get("before") or []), *(lifecycle.get("completed") or [])]}
    if "suggest" in modes:
        parts.append(
            "`suggest`: offer the action by its title and description, then stop and wait for the user's answer before doing anything else, including later actions and any file changes. Follow its instructions only if the user accepts."
        )
    if "auto" in modes:
        parts.append("`auto`: follow its instructions without asking first. Your normal tool permissions still apply.")
    return " ".join(parts)


def load_operation_lifecycle(project_root: Path | str, operation: str) -> dict[str, Any]:
    read = read_lifecycle_config(project_root)
    if read["status"] == "unconfigured":
        return {}
    if read["status"] == "invalid":
        return {"lifecycleError": to_lifecycle_error(read)}
    lifecycle: dict[str, Any] = {}
    for checkpoint in ("before", "completed"):
        actions = resolve_lifecycle_actions(read["config"], f"change.{operation}.{checkpoint}")
        if actions:
            lifecycle[checkpoint] = actions
    if not lifecycle:
        return {}
    lifecycle["handling"] = describe_handling(operation, lifecycle)
    return {"lifecycle": lifecycle}

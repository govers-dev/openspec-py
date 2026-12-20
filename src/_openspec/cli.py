"""Argument parser and console-script entrypoint."""

from __future__ import annotations

import argparse
import sys
from typing import Sequence

from _openspec import __version__
from _openspec.commands import (
    cmd_archive,
    cmd_context,
    cmd_doctor,
    cmd_init,
    cmd_instructions,
    cmd_lifecycle_actions,
    cmd_list,
    cmd_new_change,
    cmd_schemas,
    cmd_show,
    cmd_status,
    cmd_store_list,
    cmd_templates,
    cmd_validate,
    cmd_version,
    cmd_view,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="openspec",
        description="AI-native system for spec-driven development",
    )
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--no-color", action="store_true", help="Disable color output")
    sub = parser.add_subparsers(dest="command")

    init = sub.add_parser("init", help="Initialize OpenSpec in your project")
    init.add_argument("path", nargs="?", default=".")
    init.add_argument("--tools", help='Configure all, none, or a comma-separated list of tool IDs')
    init.add_argument("--skills-dir", help="Install bundled skills into this directory")
    init.add_argument("--language", help="Write new OpenSpec artifacts in this language")
    init.add_argument("--force", action="store_true", help="Accepted for compatibility; init is non-interactive")
    init.set_defaults(func=cmd_init)

    listing = sub.add_parser("list", help="List items (changes by default). Use --specs to list specs.")
    listing.add_argument("--specs", action="store_true")
    listing.add_argument("--changes", action="store_true")
    listing.add_argument("--archived", action="store_true")
    listing.add_argument("--all", action="store_true")
    listing.add_argument("--sort", choices=["recent", "name"], default="recent")
    listing.add_argument("--json", action="store_true")
    listing.add_argument("--store")
    listing.set_defaults(func=cmd_list)

    show = sub.add_parser("show", help="Show a change or spec")
    show.add_argument("item", nargs="?")
    show.add_argument("--json", action="store_true")
    show.add_argument("--type", choices=["change", "spec"])
    show.add_argument("--deltas-only", action="store_true")
    show.add_argument("--requirements-only", action="store_true")
    show.add_argument("--requirements", action="store_true")
    show.add_argument("--no-scenarios", action="store_true")
    show.add_argument("--requirement")
    show.add_argument("--store")
    show.set_defaults(func=cmd_show)

    validate = sub.add_parser("validate", help="Validate changes and specs")
    validate.add_argument("item", nargs="?")
    validate.add_argument("--all", action="store_true")
    validate.add_argument("--changes", action="store_true")
    validate.add_argument("--specs", action="store_true")
    validate.add_argument("--type", choices=["change", "spec"])
    validate.add_argument("--strict", action="store_true")
    validate.add_argument("--json", action="store_true")
    validate.add_argument("--store")
    validate.set_defaults(func=cmd_validate)

    archive = sub.add_parser("archive", help="Archive a completed change and update main specs")
    archive.add_argument("change", nargs="?")
    archive.add_argument("-y", "--yes", action="store_true")
    archive.add_argument("--skip-specs", action="store_true")
    archive.add_argument("--no-validate", action="store_true")
    archive.add_argument("--json", action="store_true")
    archive.add_argument("--store")
    archive.set_defaults(func=cmd_archive)

    status = sub.add_parser("status", help="Display artifact completion status for a change")
    status.add_argument("--change")
    status.add_argument("--all", action="store_true")
    status.add_argument("--schema")
    status.add_argument("--json", action="store_true")
    status.add_argument("--store")
    status.set_defaults(func=cmd_status)

    instructions = sub.add_parser("instructions", help="Output enriched instructions for artifacts, create, apply, or archive")
    instructions.add_argument("artifact", nargs="?")
    instructions.add_argument("--change")
    instructions.add_argument("--schema")
    instructions.add_argument("--json", action="store_true")
    instructions.add_argument("--store")
    instructions.set_defaults(func=cmd_instructions)

    lifecycle = sub.add_parser("lifecycle", help="Inspect lifecycle actions configured for workflow hooks")
    life_sub = lifecycle.add_subparsers(dest="lifecycle_command")
    actions = life_sub.add_parser("actions", help="List lifecycle actions by hook (read-only; runs nothing)")
    actions.add_argument("--at")
    actions.add_argument("--json", action="store_true")
    actions.add_argument("--store")
    actions.set_defaults(func=cmd_lifecycle_actions)

    templates = sub.add_parser("templates", help="Show resolved template paths for all artifacts in a schema")
    templates.add_argument("--schema")
    templates.add_argument("--json", action="store_true")
    templates.set_defaults(func=cmd_templates)

    schemas = sub.add_parser("schemas", help="List available workflow schemas with descriptions")
    schemas.add_argument("--json", action="store_true")
    schemas.add_argument("--store")
    schemas.set_defaults(func=cmd_schemas)

    doctor = sub.add_parser("doctor", help="Report relationship health for the resolved OpenSpec root")
    doctor.add_argument("--json", action="store_true")
    doctor.add_argument("--store")
    doctor.set_defaults(func=cmd_doctor)

    context = sub.add_parser("context", help="Print the working context for the resolved OpenSpec root")
    context.add_argument("--json", action="store_true")
    context.add_argument("--store")
    context.add_argument("--code-workspace")
    context.add_argument("--force", action="store_true")
    context.set_defaults(func=cmd_context)

    new = sub.add_parser("new", help="Create new items")
    new_sub = new.add_subparsers(dest="new_command")
    change = new_sub.add_parser("change", help="Create a new change directory")
    change.add_argument("name")
    change.add_argument("--description")
    change.add_argument("--goal")
    change.add_argument("--schema")
    change.add_argument("--json", action="store_true")
    change.add_argument("--store")
    change.set_defaults(func=cmd_new_change)

    store = sub.add_parser("store", help="Team stores are omitted; list returns an empty registry")
    store_sub = store.add_subparsers(dest="store_command")
    store_list = store_sub.add_parser("list", help="List registered stores")
    store_list.add_argument("--json", action="store_true")
    store_list.set_defaults(func=cmd_store_list)

    view = sub.add_parser("view", help="Display a text dashboard of specs and changes")
    view.add_argument("--store")
    view.set_defaults(func=cmd_view)

    version = sub.add_parser("version", help="Report the installed OpenSpec version")
    version.add_argument("--json", action="store_true")
    version.set_defaults(func=cmd_version)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        return 0
    if args.command == "new" and not getattr(args, "new_command", None):
        parser.parse_args(["new", "--help"])
        return 0
    if args.command == "lifecycle" and not getattr(args, "lifecycle_command", None):
        parser.parse_args(["lifecycle", "--help"])
        return 0
    if args.command == "store" and not getattr(args, "store_command", None):
        print("Team stores are omitted in this Python implementation.", file=sys.stderr)
        print("openspec store list --json returns an empty registry.", file=sys.stderr)
        return 1
    if not hasattr(args, "func"):
        parser.print_help()
        return 1
    return int(args.func(args) or 0)


if __name__ == "__main__":
    raise SystemExit(main())

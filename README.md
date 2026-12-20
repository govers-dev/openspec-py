# OpenSpec CLI (Python)

Lean, drop-in Python implementation of the [OpenSpec](https://github.com/Fission-AI/OpenSpec) command-line interface (upstream v2.4.1). Use this when a project can run Python 3.10+ and cannot use Node.js, TypeScript, or the official prebuilt binaries.

This package is an independent implementation, copyright (c) 2026 govers-dev and released under the MIT License. Bundled `skills/` and `schemas/spec-driven/` files are copied from upstream OpenSpec (copyright (c) 2025 FISSION AI INC) and remain under the MIT license. See [NOTICE](NOTICE), [LICENSE](LICENSE), and [src/_openspec/data/LICENSE.openspec](src/_openspec/data/LICENSE.openspec).

`openspec-py` is CLI-only. It has no public Python API. Install it as a command-line tool and run `openspec`; do not import it as a library dependency.

## Install

Recommended CLI-tool installs:

```bash
uv tool install openspec-py
# or
pipx install openspec-py
```

You can also install it with pip:

```bash
pip install openspec-py
```

From a local checkout:

```bash
pip install .
# or
uv tool install .
```

For development:

```bash
pip install -e ".[dev]"
pytest
```

The install provides the `openspec` console script.

## Quick start

```bash
openspec init --tools cursor
openspec new change add-auth
openspec status --change add-auth --json
openspec instructions proposal --change add-auth --json
# author proposal.md, delta specs, design.md, and tasks.md
openspec validate add-auth
openspec archive add-auth --yes
```

`openspec init` is non-interactive. It creates `openspec/specs/`, `openspec/changes/`, `openspec/changes/archive/`, and `openspec/config.yaml`, then copies the bundled skills into editor directories.

- `--tools cursor,claude` installs into `.cursor/skills` and `.claude/skills`
- `--tools all` installs into the common editor directories this package supports
- `--tools none` scaffolds the project without installing skills
- `--skills-dir PATH` installs into a custom directory
- With no `--tools` flag, init detects existing editor directories, or installs into `.cursor/skills`, `.claude/skills`, and `.github/skills`

## Supported commands

| Command | Purpose |
| --- | --- |
| `openspec init [path]` | Scaffold `openspec/` and install bundled skills |
| `openspec new change <name>` | Create a change directory and `.openspec.yaml` |
| `openspec status [--change <name>] [--all] [--json]` | Artifact dependency status |
| `openspec instructions <artifact\|apply\|archive\|create> [--change <name>] [--json]` | Artifact, apply, archive, and create instructions |
| `openspec list [--specs] [--json]` | List changes or specs |
| `openspec show <item> [--type change\|spec] [--json]` | Show a change or spec |
| `openspec validate [item] [--strict] [--all] [--changes] [--specs] [--json]` | Validate specs and delta specs |
| `openspec archive <change> [--yes] [--skip-specs] [--no-validate] [--json]` | Merge deltas and archive the change |
| `openspec context [--json]` | Working-context brief for the resolved root |
| `openspec schemas [--json]` | List available workflow schemas |
| `openspec templates [--json]` | Show resolved template paths |
| `openspec doctor [--json]` | Root health report |
| `openspec lifecycle actions [--json]` | Read lifecycle actions from `openspec/config.yaml` |
| `openspec store list --json` | Empty store registry so skills can probe stores |
| `openspec view` | Text listing of specs and changes |

JSON commands follow the upstream agent contract: one pretty-printed document on stdout, camelCase workflow payloads, and `root.store_id` only when a store is selected. `--store <id>` is accepted and fails with `unknown_store` because team stores are omitted.

## Intentionally omitted

This package leaves out the heavier upstream surfaces:

- Team stores, worksets, and presets
- Telemetry
- `openspec update`, migrations, and legacy cleanup
- Shell completions
- Generated fingerprint tables
- The full set of editor-specific adapters
- The interactive TUI (`openspec view` prints a text listing instead)
- `openspec config profile`, `openspec update`, and `openspec feedback`

Skills that mention those omitted commands should treat them as unavailable and continue with the core workflow above.

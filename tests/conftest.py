from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    return tmp_path


def run_cli(*args: str, cwd: Path, check: bool = False) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
    result = subprocess.run(
        [sys.executable, "-m", "_openspec", *args],
        cwd=cwd,
        text=True,
        capture_output=True,
        env=env,
    )
    if check and result.returncode != 0:
        raise AssertionError(f"openspec {' '.join(args)} failed ({result.returncode}):\n{result.stderr}\n{result.stdout}")
    return result


def run_json(*args: str, cwd: Path) -> tuple[int, object]:
    result = run_cli(*args, cwd=cwd)
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise AssertionError(f"stdout was not JSON for {' '.join(args)}:\n{result.stdout}\n{result.stderr}") from exc
    return result.returncode, payload


VALID_SPEC = """# Auth Specification

## Purpose
This capability covers user authentication and session handling for the product.

## Requirements

### Requirement: User can sign in
The system SHALL allow a registered user to sign in with email and password.

#### Scenario: Successful sign in
- **WHEN** a registered user submits valid credentials
- **THEN** the system creates a session
"""

VALID_DELTA = """# Spec Delta

## Purpose
This capability covers user authentication and session handling for the product.

## ADDED Requirements

### Requirement: User can sign in
The system SHALL allow a registered user to sign in with email and password.

#### Scenario: Successful sign in
- **WHEN** a registered user submits valid credentials
- **THEN** the system creates a session
"""

VALID_PROPOSAL = """# Add auth

## Why
Users need a way to sign in before they can use protected product features.

## What Changes
- Add email and password sign-in

## Capabilities

### New Capabilities
- `auth`: User authentication

## Impact
Touches the login page and session store.
"""

VALID_TASKS = """# Tasks

## 1. Setup

- [x] 1.1 Create the auth module and verify the files exist
"""

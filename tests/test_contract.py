from pathlib import Path

from tests.conftest import VALID_DELTA, VALID_PROPOSAL, VALID_SPEC, VALID_TASKS, run_cli, run_json


def _init(project: Path) -> None:
    result = run_cli("init", "--tools", "none", cwd=project)
    assert result.returncode == 0, result.stderr


def _seed_change(project: Path, name: str = "add-auth") -> None:
    run_cli("new", "change", name, "--json", cwd=project, check=True)
    change = project / "openspec" / "changes" / name
    (change / "proposal.md").write_text(VALID_PROPOSAL, encoding="utf-8")
    spec = change / "specs" / "auth" / "spec.md"
    spec.parent.mkdir(parents=True)
    spec.write_text(VALID_DELTA, encoding="utf-8")
    (change / "design.md").write_text("# Design\n\nUse a session cookie.\n", encoding="utf-8")
    (change / "tasks.md").write_text(VALID_TASKS, encoding="utf-8")


def test_list_json_without_root(project: Path):
    code, payload = run_json("list", "--json", cwd=project)
    assert code == 1
    assert payload["changes"] == []
    assert payload["root"] is None
    assert payload["status"][0]["code"] == "no_openspec_root"


def test_init_and_list_contract(project: Path):
    _init(project)
    assert (project / "openspec" / "specs").is_dir()
    assert (project / "openspec" / "changes" / "archive").is_dir()
    assert (project / "openspec" / "config.yaml").is_file()
    code, payload = run_json("list", "--json", cwd=project)
    assert code == 0
    assert payload["changes"] == []
    assert payload["root"]["source"] == "nearest"
    assert "path" in payload["root"]


def test_new_change_json_contract(project: Path):
    _init(project)
    code, payload = run_json("new", "change", "add-auth", "--json", cwd=project)
    assert code == 0
    assert payload["change"]["id"] == "add-auth"
    assert payload["change"]["schema"] == "spec-driven"
    assert Path(payload["change"]["metadataPath"]).is_file()
    assert payload["root"]["source"] == "nearest"

    code, failed = run_json("new", "change", "Add Auth", "--json", cwd=project)
    assert code == 1
    assert failed["change"] is None
    assert failed["status"][0]["severity"] == "error"


def test_status_and_instructions_contract(project: Path):
    _init(project)
    run_cli("new", "change", "add-auth", cwd=project, check=True)
    code, status = run_json("status", "--change", "add-auth", "--json", cwd=project)
    assert code == 0
    assert status["changeName"] == "add-auth"
    assert status["schemaName"] == "spec-driven"
    assert status["isPlanningComplete"] is False
    assert status["isComplete"] is False
    assert status["artifacts"][0]["id"] == "proposal"
    assert status["artifacts"][0]["status"] == "ready"
    assert "root" in status
    assert status["actionContext"]["mode"] == "repo-local"

    code, instructions = run_json("instructions", "proposal", "--change", "add-auth", "--json", cwd=project)
    assert code == 0
    assert instructions["artifactId"] == "proposal"
    assert instructions["outputPath"] == "proposal.md"
    assert "template" in instructions
    assert instructions["dependencies"] == []
    assert "specs" in instructions["unlocks"] or "design" in instructions["unlocks"]

    code, created = run_json("instructions", "create", "--json", cwd=project)
    assert code == 0
    assert created["root"]["source"] == "nearest"


def test_status_all_and_no_changes(project: Path):
    _init(project)
    code, payload = run_json("status", "--json", cwd=project)
    assert code == 0
    assert payload["changes"] == []
    assert payload["message"] == "No active changes."

    run_cli("new", "change", "add-auth", cwd=project, check=True)
    code, payload = run_json("status", "--all", "--json", cwd=project)
    assert code == 0
    assert payload["changes"][0]["changeName"] == "add-auth"


def test_show_list_validate_contract(project: Path):
    _init(project)
    _seed_change(project)
    specs = project / "openspec" / "specs" / "auth"
    specs.mkdir(parents=True)
    (specs / "spec.md").write_text(VALID_SPEC, encoding="utf-8")

    code, listed = run_json("list", "--specs", "--json", cwd=project)
    assert code == 0
    assert listed["specs"][0]["id"] == "auth"
    assert listed["specs"][0]["requirementCount"] == 1

    code, shown = run_json("show", "auth", "--type", "spec", "--json", "--no-scenarios", cwd=project)
    assert code == 0
    assert shown["id"] == "auth"
    assert shown["requirements"][0]["scenarios"] == []
    assert shown["requirementCount"] == 1

    code, change = run_json("show", "add-auth", "--type", "change", "--json", cwd=project)
    assert code == 0
    assert change["id"] == "add-auth"
    assert change["deltaCount"] >= 1
    assert change["deltas"][0]["operation"] == "ADDED"

    code, report = run_json("validate", "add-auth", "--json", cwd=project)
    assert code == 0
    assert report["version"] == "1.0"
    assert report["items"][0]["valid"] is True
    assert report["summary"]["totals"]["passed"] == 1

    code, missing = run_json("show", "missing-item", "--json", cwd=project)
    assert code == 1
    assert missing["status"][0]["code"] == "unknown_item"


def test_validate_failure_exit_code(project: Path):
    _init(project)
    run_cli("new", "change", "add-auth", cwd=project, check=True)
    code, report = run_json("validate", "add-auth", "--json", cwd=project)
    assert code == 1
    assert report["items"][0]["valid"] is False
    assert report["version"] == "1.0"


def test_archive_json_contract(project: Path):
    _init(project)
    _seed_change(project)
    code, payload = run_json("archive", "add-auth", "--json", "--yes", cwd=project)
    assert code == 0, payload
    assert payload["archive"]["change"] == "add-auth"
    assert payload["archive"]["archivedAs"].endswith("-add-auth")
    assert payload["archive"]["specsUpdated"] is True
    assert (project / "openspec" / "specs" / "auth" / "spec.md").is_file()
    assert not (project / "openspec" / "changes" / "add-auth").exists()


def test_archive_json_requires_name(project: Path):
    _init(project)
    code, payload = run_json("archive", "--json", cwd=project)
    assert code == 1
    assert payload["archive"] is None
    assert payload["status"][0]["code"] == "archive_change_name_required"


def test_doctor_context_schemas_lifecycle_store(project: Path):
    code, doctor = run_json("doctor", "--json", cwd=project)
    assert code == 1
    assert doctor["root"] is None
    assert doctor["status"][0]["code"] == "no_openspec_root"

    _init(project)
    code, doctor = run_json("doctor", "--json", cwd=project)
    assert code == 0
    assert doctor["root"]["healthy"] is True
    assert doctor["store"] is None
    assert doctor["references"] == []

    code, context = run_json("context", "--json", cwd=project)
    assert code == 0
    assert context["root"]["role"] == "openspec_root"
    assert context["members"] == []

    code, schemas = run_json("schemas", "--json", cwd=project)
    assert code == 0
    assert isinstance(schemas, list)
    assert schemas[0]["name"] == "spec-driven"
    assert "proposal" in schemas[0]["artifacts"]

    code, templates = run_json("templates", "--json", cwd=project)
    assert code == 0
    assert "proposal" in templates
    assert templates["proposal"]["source"] == "package"

    code, lifecycle = run_json("lifecycle", "actions", "--json", cwd=project)
    assert code == 0
    assert lifecycle["hooks"] == []
    assert "root" in lifecycle

    code, stores = run_json("store", "list", "--json", cwd=project)
    assert code == 0
    assert stores == {"stores": [], "status": []}

    code, unknown = run_json("list", "--json", "--store", "team", cwd=project)
    assert code == 1
    assert unknown["status"][0]["code"] == "unknown_store"


def test_instructions_apply_and_archive(project: Path):
    _init(project)
    _seed_change(project)
    code, apply = run_json("instructions", "apply", "--change", "add-auth", "--json", cwd=project)
    assert code == 0
    assert apply["state"] == "all_done"
    assert apply["progress"]["complete"] == 1
    code, archive = run_json("instructions", "archive", "--change", "add-auth", "--json", cwd=project)
    assert code == 0
    assert archive["changeName"] == "add-auth"
    assert "root" in archive


def test_init_installs_bundled_skills(project: Path):
    result = run_cli("init", "--tools", "cursor,claude", cwd=project)
    assert result.returncode == 0, result.stderr
    assert (project / ".cursor" / "skills" / "openspec-propose" / "SKILL.md").is_file()
    assert (project / ".claude" / "skills" / "openspec-archive-change" / "SKILL.md").is_file()
    custom = run_cli("init", "--skills-dir", "custom-skills", "--tools", "none", cwd=project)
    assert custom.returncode == 0
    assert (project / "custom-skills" / "openspec" / "SKILL.md").is_file()

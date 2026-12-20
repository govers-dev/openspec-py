from pathlib import Path

from tests.conftest import VALID_DELTA, VALID_PROPOSAL, VALID_TASKS, run_cli, run_json


def test_end_to_end_workflow(project: Path):
    init = run_cli("init", "--tools", "cursor", cwd=project)
    assert init.returncode == 0, init.stderr
    assert (project / ".cursor" / "skills" / "openspec-new-change" / "SKILL.md").is_file()

    created = run_cli("new", "change", "add-auth", "--json", cwd=project)
    assert created.returncode == 0, created.stderr

    code, status = run_json("status", "--change", "add-auth", "--json", cwd=project)
    assert code == 0
    assert status["artifacts"][0]["status"] == "ready"

    code, instructions = run_json("instructions", "proposal", "--change", "add-auth", "--json", cwd=project)
    assert code == 0
    change = project / "openspec" / "changes" / "add-auth"
    (change / "proposal.md").write_text(VALID_PROPOSAL, encoding="utf-8")

    code, status = run_json("status", "--change", "add-auth", "--json", cwd=project)
    ready = [item["id"] for item in status["artifacts"] if item["status"] == "ready"]
    assert "specs" in ready
    assert "design" in ready

    spec = change / "specs" / "auth" / "spec.md"
    spec.parent.mkdir(parents=True)
    spec.write_text(VALID_DELTA, encoding="utf-8")
    (change / "design.md").write_text("# Design\n\nStore sessions in a signed cookie.\n", encoding="utf-8")
    (change / "tasks.md").write_text(VALID_TASKS, encoding="utf-8")

    code, status = run_json("status", "--change", "add-auth", "--json", cwd=project)
    assert status["isPlanningComplete"] is True

    code, report = run_json("validate", "add-auth", "--json", cwd=project)
    assert code == 0, report
    assert report["items"][0]["valid"] is True

    archived = run_cli("archive", "add-auth", "--yes", "--json", cwd=project)
    assert archived.returncode == 0, archived.stdout + archived.stderr

    main_spec = (project / "openspec" / "specs" / "auth" / "spec.md").read_text(encoding="utf-8")
    assert "### Requirement: User can sign in" in main_spec
    assert "SHALL allow a registered user to sign in" in main_spec
    archive_dirs = list((project / "openspec" / "changes" / "archive").iterdir())
    assert len(archive_dirs) == 1
    assert archive_dirs[0].name.endswith("-add-auth")
    assert (archive_dirs[0] / "proposal.md").is_file()
    assert not (project / "openspec" / "changes" / "add-auth").exists()

    code, specs = run_json("validate", "--specs", "--json", cwd=project)
    assert code == 0, specs
    assert specs["items"][0]["valid"] is True

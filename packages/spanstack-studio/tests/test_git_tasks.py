# Git service (temp repo flow) and task runner.
import shutil
import subprocess
import sys
import time

import pytest
from spanstack_studio import GitService, LogStore, StudioError, TaskRunner, Workspace


def git(cwd, *argv):
    subprocess.run(["git", *argv], cwd=cwd, check=True, capture_output=True, text=True)


@pytest.fixture()
def repo(tmp_path):
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "config", "user.email", "studio@test.invalid")
    git(tmp_path, "config", "user.name", "Studio Test")
    (tmp_path / "a.txt").write_text("one\n", encoding="utf-8")
    git(tmp_path, "add", "a.txt")
    git(tmp_path, "commit", "-q", "-m", "initial")
    return GitService(Workspace(tmp_path)), tmp_path


def test_git_non_repo_is_clear_error(tmp_path):
    service = GitService(Workspace(tmp_path))
    with pytest.raises(StudioError) as excinfo:
        service.status()
    assert excinfo.value.status == 409


def test_git_status_diff_stage_commit_flow(repo):
    service, tmp_path = repo
    (tmp_path / "a.txt").write_text("two\n", encoding="utf-8")
    (tmp_path / "b.txt").write_text("new\n", encoding="utf-8")
    status = service.status()
    assert status["branch"] == "main"
    assert status["unstaged"] == [{"path": "a.txt", "status": "M"}]
    assert status["untracked"] == [{"path": "b.txt", "status": "??"}]
    assert "-one" in service.diff(path="a.txt")["diff"]

    service.stage(["a.txt", "b.txt"])
    status = service.status()
    assert {entry["path"] for entry in status["staged"]} == {"a.txt", "b.txt"}
    assert "+two" in service.diff(staged=True)["diff"]

    service.unstage(["b.txt"])
    assert {entry["path"] for entry in service.status()["staged"]} == {"a.txt"}

    result = service.commit("second")
    assert result["ok"] and result["commit"]
    with pytest.raises(StudioError, match="nothing staged"):
        service.commit("empty")

    log = service.log(limit=5)["commits"]
    assert [commit["subject"] for commit in log] == ["second", "initial"]
    blame = service.blame("a.txt")["lines"]
    assert blame[0]["content"] == "two"
    assert blame[0]["author"] == "Studio Test"


def test_git_branch_switch_stash_and_discard_guard(repo):
    service, tmp_path = repo
    service.create_branch("feature")
    assert {b["name"] for b in service.branches()["branches"]} == {"main", "feature"}
    service.switch_branch("feature")
    assert service.branches()["current"] == "feature"
    service.switch_branch("main")

    (tmp_path / "a.txt").write_text("changed\n", encoding="utf-8")
    with pytest.raises(StudioError, match="confirm"):
        service.discard(["a.txt"], confirm=False)
    service.discard(["a.txt"], confirm=True)
    assert (tmp_path / "a.txt").read_text() == "one\n"

    (tmp_path / "a.txt").write_text("stashed\n", encoding="utf-8")
    service.stash("push", message="wip")
    assert (tmp_path / "a.txt").read_text() == "one\n"
    assert len(service.stash_list()["stash"]) == 1
    service.stash("pop")
    assert (tmp_path / "a.txt").read_text() == "stashed\n"
    with pytest.raises(StudioError):
        service.create_branch("../evil")


def wait_task(runner, task_id, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        task = runner.get_task(task_id)
        if task["status"] != "running":
            return task
        time.sleep(0.02)
    raise AssertionError("task did not finish")


def test_task_runner_echo_and_logs(tmp_path):
    logs = LogStore()
    runner = TaskRunner(Workspace(tmp_path), log_store=logs)
    task = runner.run(argv=[sys.executable, "-c", "print('hello task')"])
    finished = wait_task(runner, task["id"])
    assert finished["status"] == "exited"
    assert finished["exit_code"] == 0
    assert "hello task" in finished["output"]
    assert logs.query(source=f"task:{task['id']}", q="hello")
    assert runner.list_tasks()[0]["id"] == task["id"]
    with pytest.raises(StudioError):
        runner.run(argv="echo shell strings are not allowed")
    with pytest.raises(StudioError):
        runner.run(preset="nope")


def test_task_runner_cancel(tmp_path):
    runner = TaskRunner(Workspace(tmp_path))
    task = runner.run(argv=[sys.executable, "-c", "import time; time.sleep(30)"])
    time.sleep(0.3)
    runner.cancel(task["id"])
    finished = wait_task(runner, task["id"])
    assert finished["status"] == "cancelled"


@pytest.mark.skipif(shutil.which("spanstack") is None, reason="spanstack CLI not on PATH")
def test_task_runner_preset_doctor(tmp_path):
    runner = TaskRunner(Workspace(tmp_path))
    task = runner.run(preset="doctor")
    finished = wait_task(runner, task["id"], timeout=30)
    assert finished["preset"] == "doctor"
    assert "Spanstack doctor" in finished["output"]

# Git service for Spanstack Studio: the git CLI via argv arrays only,
# always confined to the workspace.  A non-repo workspace yields a clear
# 409 StudioError, never a crash.
from __future__ import annotations

import os
import re
import subprocess
from typing import Any

from spanstack_studio.errors import StudioError
from spanstack_studio.workspace import Workspace

_BRANCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]*$")


class GitService:
    def __init__(self, workspace: Workspace) -> None:
        self.workspace = workspace

    # -- plumbing --------------------------------------------------------------
    def _git(self, argv: list[str], check: bool = True) -> subprocess.CompletedProcess[str]:
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
        try:
            result = subprocess.run(
                ["git", *argv],
                cwd=str(self.workspace.root),
                capture_output=True,
                text=True,
                timeout=30,
                env=env,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise StudioError(f"git failed to run: {exc}", status=500) from exc
        if check and result.returncode != 0:
            message = (result.stderr or result.stdout).strip() or f"git {' '.join(argv)} failed"
            raise StudioError(message, status=400)
        return result

    def is_repo(self) -> bool:
        result = self._git(["rev-parse", "--is-inside-work-tree"], check=False)
        return result.returncode == 0 and result.stdout.strip() == "true"

    def _require_repo(self) -> None:
        if not self.is_repo():
            raise StudioError("workspace is not a git repository", status=409)

    def _confined_paths(self, paths: Any) -> list[str]:
        if not isinstance(paths, list) or not paths:
            raise StudioError("paths must be a non-empty array", status=400)
        confined = []
        for path in paths:
            resolved = self.workspace.resolve(str(path))
            if resolved == self.workspace.root:
                raise StudioError("path must not be the workspace root", status=400)
            confined.append(self.workspace.relative(resolved))
        return confined

    # -- read --------------------------------------------------------------------
    def status(self) -> dict[str, Any]:
        self._require_repo()
        branch_result = self._git(["symbolic-ref", "--short", "-q", "HEAD"], check=False)
        branch = branch_result.stdout.strip()
        if not branch:
            branch = self._git(["rev-parse", "--abbrev-ref", "HEAD"], check=False).stdout.strip()
        ahead = behind = 0
        counts = self._git(
            ["rev-list", "--left-right", "--count", "@{upstream}...HEAD"], check=False
        )
        if counts.returncode == 0:
            parts = counts.stdout.split()
            if len(parts) == 2:
                behind, ahead = int(parts[0]), int(parts[1])
        staged: list[dict[str, str]] = []
        unstaged: list[dict[str, str]] = []
        untracked: list[dict[str, str]] = []
        porcelain = self._git(["status", "--porcelain=v1", "-uall"]).stdout
        for line in porcelain.splitlines():
            if len(line) < 4:
                continue
            index_status, work_status, path = line[0], line[1], line[3:]
            if " -> " in path:
                path = path.split(" -> ", 1)[1]
            path = path.strip('"')
            if index_status == "?" and work_status == "?":
                untracked.append({"path": path, "status": "??"})
                continue
            if index_status not in (" ", "?"):
                staged.append({"path": path, "status": index_status})
            if work_status not in (" ", "?"):
                unstaged.append({"path": path, "status": work_status})
        return {
            "branch": branch or None,
            "ahead": ahead,
            "behind": behind,
            "staged": staged,
            "unstaged": unstaged,
            "untracked": untracked,
        }

    def diff(self, path: str | None = None, staged: bool = False) -> dict[str, Any]:
        self._require_repo()
        argv = ["diff"]
        if staged:
            argv.append("--cached")
        if path:
            argv += ["--", *self._confined_paths([path])]
        result = self._git(argv)
        return {"path": path, "staged": staged, "diff": result.stdout}

    def log(self, limit: int = 20) -> dict[str, Any]:
        self._require_repo()
        limit = max(1, min(limit, 200))
        result = self._git(
            [
                "log",
                f"-n{limit}",
                "--date=iso",
                "--pretty=format:%H%x1f%h%x1f%an%x1f%ad%x1f%s",
            ],
            check=False,
        )
        commits = []
        if result.returncode == 0:
            for line in result.stdout.splitlines():
                parts = line.split("\x1f")
                if len(parts) == 5:
                    commits.append(
                        {
                            "hash": parts[0],
                            "short": parts[1],
                            "author": parts[2],
                            "date": parts[3],
                            "subject": parts[4],
                        }
                    )
        return {"commits": commits}

    def branches(self) -> dict[str, Any]:
        self._require_repo()
        result = self._git(["branch", "--format=%(refname:short)%09%(HEAD)"])
        branches = []
        current: str | None = None
        for line in result.stdout.splitlines():
            name, _, head = line.partition("\t")
            is_current = head.strip() == "*"
            if is_current:
                current = name
            branches.append({"name": name, "current": is_current})
        return {"branches": branches, "current": current}

    def stash_list(self) -> dict[str, Any]:
        self._require_repo()
        result = self._git(["stash", "list"])
        entries: list[dict[str, Any]] = []
        for line in result.stdout.splitlines():
            ref, _, message = line.partition(": ")
            match = re.search(r"\{(\d+)\}", ref)
            entries.append(
                {
                    "index": int(match.group(1)) if match else len(entries),
                    "ref": ref,
                    "message": message,
                }
            )
        return {"stash": entries}

    def blame(self, path: str) -> dict[str, Any]:
        self._require_repo()
        confined = self._confined_paths([path])[0]
        result = self._git(["blame", "--line-porcelain", "--", confined])
        lines: list[dict[str, Any]] = []
        commit = ""
        author = ""
        line_no = 0
        for raw in result.stdout.splitlines():
            if raw.startswith("\t"):
                lines.append(
                    {
                        "line": line_no,
                        "commit": commit,
                        "author": author,
                        "content": raw[1:],
                    }
                )
            elif re.match(r"^[0-9a-f]{40} ", raw):
                parts = raw.split()
                commit = parts[0]
                line_no = int(parts[2]) if len(parts) > 2 else line_no + 1
            elif raw.startswith("author "):
                author = raw[len("author ") :]
        return {"path": confined, "lines": lines}

    # -- mutations -----------------------------------------------------------------
    def stage(self, paths: Any) -> dict[str, Any]:
        self._require_repo()
        confined = self._confined_paths(paths)
        self._git(["add", "--", *confined])
        return {"ok": True, "paths": confined}

    def unstage(self, paths: Any) -> dict[str, Any]:
        self._require_repo()
        confined = self._confined_paths(paths)
        result = self._git(["restore", "--staged", "--", *confined], check=False)
        if result.returncode != 0:
            # Fresh repo with no HEAD yet: restore --staged cannot work.
            self._git(["reset", "-q", "--", *confined])
        return {"ok": True, "paths": confined}

    def discard(self, paths: Any, confirm: bool) -> dict[str, Any]:
        self._require_repo()
        if confirm is not True:
            raise StudioError("discard is destructive and requires confirm: true", status=400)
        confined = self._confined_paths(paths)
        tracked = set(self._git(["ls-files", "--", *confined]).stdout.splitlines())
        tracked_paths = [path for path in confined if path in tracked]
        if tracked_paths:
            self._git(["restore", "--", *tracked_paths])
        for path in confined:
            if path not in tracked:
                target = self.workspace.resolve(path)
                if target.is_file() or target.is_symlink():
                    target.unlink()
        return {"ok": True, "paths": confined}

    def commit(self, message: str) -> dict[str, Any]:
        self._require_repo()
        if not message or not str(message).strip():
            raise StudioError("commit message must not be empty", status=400)
        staged_check = self._git(["diff", "--cached", "--quiet"], check=False)
        if staged_check.returncode == 0:
            raise StudioError("nothing staged to commit", status=400)
        result = self._git(["commit", "-m", str(message)])
        head = self._git(["rev-parse", "HEAD"], check=False).stdout.strip()
        return {"ok": True, "commit": head or None, "output": result.stdout.strip()}

    @staticmethod
    def _validate_branch(name: Any) -> str:
        text = str(name or "")
        if (
            not _BRANCH_RE.match(text)
            or ".." in text
            or text.endswith(("/", ".lock"))
            or "//" in text
        ):
            raise StudioError(f"invalid branch name: {text!r}", status=400)
        return text

    def create_branch(self, name: Any) -> dict[str, Any]:
        self._require_repo()
        branch = self._validate_branch(name)
        self._git(["branch", branch])
        return {"ok": True, "branch": branch}

    def switch_branch(self, name: Any) -> dict[str, Any]:
        self._require_repo()
        branch = self._validate_branch(name)
        self._git(["switch", branch])
        return {"ok": True, "branch": branch}

    def stash(self, action: str, message: str | None = None) -> dict[str, Any]:
        self._require_repo()
        if action == "push":
            argv = ["stash", "push"]
            if message:
                argv += ["-m", str(message)]
            result = self._git(argv)
            return {"ok": True, "action": "push", "output": result.stdout.strip()}
        if action == "pop":
            result = self._git(["stash", "pop"])
            return {"ok": True, "action": "pop", "output": result.stdout.strip()}
        raise StudioError("stash action must be 'push' or 'pop'", status=400)

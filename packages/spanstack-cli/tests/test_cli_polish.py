# CLI polish contract: --help everywhere, exit codes, doctor --json,
# non-interactive (no prompts outside the explicit repl), and the
# release/security/docs workflow invariants.
import argparse
import json
import re
from pathlib import Path

import pytest
from spanstack_cli import main as cli_main
from spanstack_cli.main import build_parser, main

REPO_ROOT = Path(__file__).resolve().parents[3]


def _walk(parser, prefix=()):
    yield prefix, parser
    for action in parser._actions:  # noqa: SLF001 - test introspection
        if isinstance(action, argparse._SubParsersAction):  # noqa: SLF001
            for name, subparser in action.choices.items():
                yield from _walk(subparser, (*prefix, name))


def test_every_command_has_description_arg_help_and_epilog():
    parser = build_parser()
    commands = list(_walk(parser))
    assert len(commands) > 80  # the full tree, not a sample
    for path, subparser in commands:
        assert subparser.description, f"{' '.join(path) or '<root>'}: no description"
        assert subparser.epilog and "Exit codes" in subparser.epilog, path
        for action in subparser._actions:  # noqa: SLF001
            if action.help == argparse.SUPPRESS:
                continue
            assert action.help, f"{' '.join(path)}: argument {action.dest} has no help"


def test_every_command_help_exits_zero(capsys):
    parser = build_parser()
    for path, _subparser in _walk(parser):
        with pytest.raises(SystemExit) as excinfo:
            parser.parse_args([*path, "--help"])
        assert excinfo.value.code == 0, path
        out = capsys.readouterr().out
        assert "usage:" in out, path


def test_bare_group_commands_print_their_own_help(capsys):
    for group in ("create", "frontend", "styling", "ai", "data", "queue", "workers", "visual"):
        assert main([group]) == 0
        out = capsys.readouterr().out
        assert f"usage: spanstack {group}" in out, group


def test_exit_codes_usage_vs_runtime(capsys):
    with pytest.raises(SystemExit) as excinfo:
        main(["no-such-command"])
    assert excinfo.value.code == 2  # argparse usage error
    with pytest.raises(SystemExit) as excinfo:
        main(["new"])  # missing required name
    assert excinfo.value.code == 2
    # Missing confirmation flag / bad choice value: usage (2), and the
    # message says exactly what to pass instead of prompting.
    assert main(["tenant", "delete", "acme"]) == 2
    assert "--yes" in capsys.readouterr().err
    assert main(["sso", "--provider", "nope"]) == 2
    assert "google" in capsys.readouterr().err
    assert main(["queue", "retry"]) == 2
    assert "--all" in capsys.readouterr().err
    # Runtime failure: 1.
    assert main(["routes", "--app", "no_such_module_xyz:app"]) == 1
    assert "error:" in capsys.readouterr().err


def test_uncaught_errors_are_actionable_not_tracebacks(monkeypatch, capsys):
    parser = argparse.ArgumentParser(prog="spanstack")
    sub = parser.add_subparsers(dest="command")
    boom = sub.add_parser("boom")

    def _raise(_args):
        raise RuntimeError("kaboom-detail")

    boom.set_defaults(func=_raise)
    monkeypatch.setattr(cli_main, "build_parser", lambda: parser)
    monkeypatch.delenv("SPANSTACK_DEBUG", raising=False)
    assert main(["boom"]) == 1
    err = capsys.readouterr().err
    assert "error: kaboom-detail" in err
    assert "spanstack boom --help" in err
    assert "Traceback" not in err
    # SPANSTACK_DEBUG=1 restores the traceback for developers.
    monkeypatch.setenv("SPANSTACK_DEBUG", "1")
    with pytest.raises(RuntimeError):
        main(["boom"])


def test_doctor_text_and_json(capsys):
    assert main(["doctor"]) == 0
    out = capsys.readouterr().out
    for needle in ("platform", "cwd", "virtualenv", "native (Rust)", "result        OK"):
        assert needle in out
    assert main(["doctor", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] is True
    assert report["package_count"] == 82
    assert report["python"] and report["platform"] and report["cwd"]
    assert set(report["tools"]) == {"uv", "cargo", "rustc", "node", "npm", "git"}
    assert all(version for version in report["packages"].values())
    # Diagnostics report key status, never a key value.
    assert (
        report["ai_api_key"] in {"not required", "set", "missing"} or "key" in report["ai_api_key"]
    )


def test_no_interactive_prompts_outside_repl():
    src = REPO_ROOT / "packages" / "spanstack-cli" / "src" / "spanstack_cli"
    offenders = []
    for path in src.rglob("*.py"):
        if path.name == "language.py":  # the explicit `spanstack repl`
            continue
        for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if re.search(r"(?<![\w.])input\(", line) or "getpass" in line:
                offenders.append(f"{path.name}:{line_no}")
    assert offenders == []


def _workflow(name: str) -> str:
    return (REPO_ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8")


def test_release_workflow_is_manual_dry_run_by_default():
    text = _workflow("release.yml")
    assert "workflow_dispatch:" in text
    # No automatic trigger can reach publish.
    for trigger in ("\n  push:", "\n  pull_request:", "\n  schedule:", "tags:"):
        assert trigger not in text, trigger
    assert "default: true" in text  # dry_run
    assert "if: ${{ !inputs.dry_run }}" in text
    assert "environment:" in text and "name: release" in text
    assert "id-token: write" in text
    assert "pypa/gh-action-pypi-publish@" in text
    assert "testpypi" in text and "pypi" in text
    assert "SHA256SUMS" in text and "sbom" in text.lower()
    # Least privilege: write access is only the OIDC token.
    assert "contents: write" not in text
    assert "TODO(supply-chain): pin" in text  # SHA pinning honestly open


def test_security_and_docs_workflows():
    security = _workflow("security.yml")
    assert "push:" in security and "pull_request:" in security
    assert "cron:" in security  # weekly
    assert "scripts/secret-scan.py" in security
    assert "pip-audit" in security and "continue-on-error: true" in security
    assert "contents: write" not in security
    docs = _workflow("docs.yml")
    assert "push:" in docs and "pull_request:" in docs
    assert "docs build" in docs and "check_links" in docs
    assert "contents: write" not in docs

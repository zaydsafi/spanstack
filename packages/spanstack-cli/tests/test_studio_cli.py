# CLI studio/lsp commands, exercised only through add_studio_commands
# (main.py wiring is separate).
import argparse

import spanstack_cli.studio as studio_cli
from spanstack_cli.studio import add_studio_commands


def build_parser():
    parser = argparse.ArgumentParser(prog="spanstack")
    add_studio_commands(parser.add_subparsers(dest="command"))
    return parser


def test_studio_parser_defaults_and_options():
    args = build_parser().parse_args(["studio"])
    assert args.port == 8765
    assert args.host == "127.0.0.1"
    assert args.workspace == "."
    assert args.no_open is False
    assert args.token is None

    args = build_parser().parse_args(
        ["studio", "--port", "9000", "--workspace", "/tmp/ws", "--no-open", "--token", "abc"]
    )
    assert (args.port, args.workspace, args.no_open, args.token) == (9000, "/tmp/ws", True, "abc")

    args = build_parser().parse_args(["lsp"])
    assert args.command == "lsp"


def test_studio_command_prints_url_with_token(tmp_path, monkeypatch, capsys):
    served = {}

    def fake_run_dev_server(app, host, port):
        served["host"] = host
        served["port"] = port
        served["token"] = app.state["studio_token"]

    monkeypatch.setattr(studio_cli, "run_dev_server", fake_run_dev_server)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    args = build_parser().parse_args(
        ["studio", "--workspace", str(tmp_path), "--no-open", "--port", "8766"]
    )
    assert args.func(args) == 0
    out = capsys.readouterr().out
    assert f"http://127.0.0.1:8766/?token={served['token']}" in out
    assert served["port"] == 8766


def test_studio_command_rejects_missing_workspace(tmp_path, capsys):
    args = build_parser().parse_args(["studio", "--workspace", str(tmp_path / "nope"), "--no-open"])
    assert args.func(args) == 1
    assert "not a directory" in capsys.readouterr().err

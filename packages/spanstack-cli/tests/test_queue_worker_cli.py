# Milestone 10 CLI: `spanstack queue ...`, doctor packages, workers status.
import json

from spanstack_cli.main import main
from spanstack_queues import Queue, SQLiteBackend


def _seed_queue(db, tmp_path):
    (tmp_path / "handlers.py").write_text(
        "from spanstack_queues import Queue, SQLiteBackend\n"
        f"queue = Queue(SQLiteBackend({str(db)!r}))\n"
        "seen = []\n"
        "@queue.handler()\n"
        "async def greet(payload):\n"
        "    seen.append(payload['name'])\n"
        "@queue.handler()\n"
        "async def boom(payload):\n"
        "    raise RuntimeError('kaput')\n"
    )
    queue = Queue(SQLiteBackend(db))
    queue.dispatch("greet", {"name": "Salahuddin"})
    queue.dispatch("boom", max_retries=0)
    queue.backend.close()


def test_queue_cli_work_stats_failed_retry_flush(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    db = tmp_path / "jobs.sqlite3"
    _seed_queue(db, tmp_path)

    assert main(["queue", "stats", "--db", str(db)]) == 0
    stats = json.loads(capsys.readouterr().out)
    assert stats["by_status"] == {"pending": 2}

    assert (
        main(
            [
                "queue",
                "work",
                "--db",
                str(db),
                "--app",
                "handlers:queue",
                "--once",
                "--max-jobs",
                "10",
            ]
        )
        == 0
    )
    assert "Processed 2" in capsys.readouterr().out

    assert main(["queue", "failed", "--db", str(db)]) == 0
    out = capsys.readouterr().out
    assert "boom" in out and "kaput" in out
    failed_id = out.split()[0]

    assert main(["queue", "retry", failed_id, "--db", str(db)]) == 0
    capsys.readouterr()
    assert main(["queue", "stats", "--db", str(db)]) == 0
    stats = json.loads(capsys.readouterr().out)
    assert stats["by_status"] == {"completed": 1, "pending": 1}

    assert main(["queue", "flush", "--db", str(db)]) == 0
    assert "Flushed 2" in capsys.readouterr().out
    assert main(["queue", "failed", "--db", str(db)]) == 0
    assert "No failed" in capsys.readouterr().out


def test_doctor_lists_71_packages(capsys):
    assert main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "packages      71" in out
    assert "spanstack_queues" in out
    assert "spanstack_cache" in out


def test_workers_status_without_state_file(tmp_path, capsys):
    assert main(["workers", "status", "--state-file", str(tmp_path / "none.json")]) == 1
    assert "no supervisor state" in capsys.readouterr().err


def test_workers_status_reads_state_file(tmp_path, capsys):
    import os

    state = {
        "supervisor_pid": os.getpid(),
        "app": "app.main:app",
        "host": "127.0.0.1",
        "port": 8000,
        "reuse_port": True,
        "workers": [
            {
                "index": 0,
                "pid": os.getpid(),
                "port": 8000,
                "status": "healthy",
                "restarts": 1,
                "cpu_seconds": 0.5,
                "rss_bytes": 1024,
            }
        ],
    }
    state_file = tmp_path / "workers.json"
    state_file.write_text(json.dumps(state))
    assert main(["workers", "status", "--state-file", str(state_file)]) == 0
    out = capsys.readouterr().out
    assert "worker-0" in out and "healthy" in out and "alive=True" in out

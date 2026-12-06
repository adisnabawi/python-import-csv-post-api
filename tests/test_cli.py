import os
import subprocess
import sys

import pytest

from tests.conftest import EDUCATION_CSV, ENERGY_CSV, ROOT


@pytest.fixture(autouse=True)
def no_env(monkeypatch):
    monkeypatch.delenv("API_URL", raising=False)
    monkeypatch.delenv("API_TOKEN", raising=False)


def test_requires_url_unless_dry_run(cli, capsys):
    with pytest.raises(SystemExit) as exc:
        cli.parse_args([])
    assert exc.value.code == 2
    assert "API URL is required" in capsys.readouterr().err


def test_map_overrides_preset(cli):
    args = cli.parse_args(["--dry-run", "--preset", "energy", "--map", "a=B"])
    assert args.mapping == {"a": "B"}
    assert args.mapping_label == "custom"


def test_preset(cli):
    args = cli.parse_args(["--dry-run", "--preset", "education"])
    assert args.mapping["student_id"] == "Student ID"
    assert args.mapping_label == "education"


def test_bad_map_is_usage_error(cli):
    with pytest.raises(SystemExit) as exc:
        cli.parse_args(["--dry-run", "--map", "oops"])
    assert exc.value.code == 2


def test_dry_run_auto_detects_each_file(cli, write_csv, tmp_path, capsys):
    write_csv("e.csv", ENERGY_CSV)
    write_csv("s.csv", EDUCATION_CSV)
    assert cli.main([str(tmp_path), "--dry-run", "--token", "secret"]) == 0
    out = capsys.readouterr().out
    assert "(mapping: energy)" in out and "(mapping: education)" in out
    assert out.count("[dry-run]") == 3
    assert "secret" not in out
    assert "Done: 2 file(s), 3 sent, 0 failed." in out


def test_exit_1_when_rows_fail(cli, write_csv, fake_post, capsys):
    fake_post(200, 500)
    path = write_csv("e.csv", ENERGY_CSV)
    assert cli.main([str(path), "--url", "http://api", "--retries", "0"]) == 1
    captured = capsys.readouterr()
    assert "1 sent, 1 failed" in captured.out
    assert "e.csv:3 500" in captured.err


def test_exit_2_when_file_skipped(cli, write_csv, capsys):
    path = write_csv("x.csv", "foo\n1\n")
    assert cli.main([str(path), "--dry-run"]) == 2
    assert "no preset matches" in capsys.readouterr().err


def test_exit_2_for_missing_path(cli, tmp_path, capsys):
    assert cli.main([str(tmp_path / "missing"), "--dry-run"]) == 2
    assert "no such file" in capsys.readouterr().err


def test_exit_2_for_empty_folder(cli, tmp_path, capsys):
    assert cli.main([str(tmp_path), "--dry-run"]) == 2
    assert "no CSV files to process" in capsys.readouterr().err


def test_script_runs_on_demo_data():
    """End-to-end: run the real script as a subprocess against data/."""
    result = subprocess.run(
        [sys.executable, "import-csv-post.py", "--dry-run", "--limit", "5"],
        cwd=ROOT, capture_output=True, text=True, timeout=60,
        env={k: v for k, v in os.environ.items() if k not in ("API_URL", "API_TOKEN")},
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.count("[dry-run]") == 5

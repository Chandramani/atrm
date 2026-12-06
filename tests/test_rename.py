"""Offline rename regressions: state continuity and immutable saved evidence."""

import hashlib
import json
from pathlib import Path

import pytest

from atrm import auth, cli
from atrm.paths import config_path, state_dir

ROOT = Path(__file__).resolve().parents[1]


def test_new_installation_and_legacy_settings_are_not_split(tmp_path):
    assert config_path(tmp_path) == tmp_path / "atrm.toml"
    legacy = tmp_path / "anton.toml"
    legacy.write_text('model = "old-model"\n')
    cli.init(tmp_path)
    assert config_path(tmp_path) == legacy
    assert legacy.read_text() == 'model = "old-model"\n'
    assert not (tmp_path / "atrm.toml").exists()
    (tmp_path / "atrm.toml").write_text('model = "new-model"\n')
    assert config_path(tmp_path).name == "atrm.toml"


def test_legacy_state_keeps_tokens_and_memory_without_copying(tmp_path):
    legacy = tmp_path / ".anton"
    legacy.mkdir()
    (legacy / "tokens.json").write_text('{"test-key": "synthetic-token"}')
    (legacy / "memory.jsonl").write_text('unchanged-memory\n')
    assert state_dir(tmp_path) == legacy
    assert auth.PrivateFile(tmp_path).get("test-key") == "synthetic-token"
    assert (legacy / "memory.jsonl").read_text() == 'unchanged-memory\n'
    assert not (tmp_path / ".atrm").exists()
    (tmp_path / ".atrm").mkdir()
    with pytest.raises(ValueError, match="Both .atrm and .anton"):
        state_dir(tmp_path)


def test_cli_reads_legacy_memory_without_a_second_state_store(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "anton.toml").write_text('model = "test-model"\n')
    (tmp_path / ".anton").mkdir()
    for argv in (["memory", "add", "Use concise briefs"], ["memory"]):
        with pytest.raises(SystemExit) as exit_info:
            cli.main(argv)
        assert exit_info.value.code == 0
    assert "Use concise briefs" in capsys.readouterr().out
    assert (tmp_path / ".anton/memory.jsonl").is_file()
    assert not (tmp_path / ".atrm").exists()


def test_historical_evaluation_bytes_and_inventory_are_preserved():
    record = json.loads((ROOT / "docs/atrm-rename-provenance.json").read_text())
    inventory = record["historical_artifacts_sha256"]
    saved = {str(p.relative_to(ROOT)) for p in (ROOT / "evals").rglob("*")
             if p.is_file() and "results" in p.relative_to(ROOT).parts}
    assert saved <= inventory.keys()
    for name, digest in inventory.items():
        assert hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == digest, name

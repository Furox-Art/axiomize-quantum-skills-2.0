"""Regression tests for boundary hardening (2026-12-09).

Confirmed escapes covered: stat-then-read size-cap bypass (special
files report size 0), unbounded candidates/JSONL/submission reads,
and bundle import writing through a pre-existing symlink in dest.
"""
from __future__ import annotations

import argparse
import json
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from axiomize import cli as axiomize_cli
from axiomize.reasoning import cli as reasoning_cli
from axiomize.reasoning.benchmark import evaluate, validate_submission
from axiomize.runs import compare as runs_compare
from axiomize.runs.bundle import import_run
from axiomize.runs.state import _read_json_bounded
from axiomize.limits import MAX_RUN_JSON_BYTES

BIG = MAX_RUN_JSON_BYTES + 1024


def _patch_stat_size(monkeypatch, name: str) -> None:
    """Report st_size=0 (like /dev/zero) for one file name only."""
    real_stat = Path.stat

    def fake_stat(self, *, follow_symlinks=True):
        result = real_stat(self, follow_symlinks=follow_symlinks)
        if follow_symlinks and self.name == name:
            return SimpleNamespace(st_size=0)
        return result

    monkeypatch.setattr(Path, "stat", fake_stat)


def test_run_state_bounded_read_ignores_stat_size(tmp_path, monkeypatch) -> None:
    path = tmp_path / "run.json"
    path.write_bytes(b"x" * BIG)
    _patch_stat_size(monkeypatch, "run.json")
    with pytest.raises(ValueError, match="exceeds hard size limit"):
        _read_json_bounded(path)


def test_cli_load_object_bounded_read_ignores_stat_size(tmp_path, monkeypatch) -> None:
    path = tmp_path / "input.json"
    path.write_bytes(b"x" * BIG)
    _patch_stat_size(monkeypatch, "input.json")
    with pytest.raises(ValueError, match="exceeds hard JSON input limit"):
        axiomize_cli._load_object(str(path))


def test_reasoning_candidates_bounded_read(tmp_path) -> None:
    path = tmp_path / "candidates.json"
    path.write_bytes(b"x" * BIG)
    with pytest.raises(ValueError, match="exceeds"):
        reasoning_cli._cmd_select(argparse.Namespace(candidates=path))


def test_compare_manifest_bounded_read(tmp_path) -> None:
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "manifest.json").write_bytes(b"x" * BIG)
    with pytest.raises(ValueError, match="exceeds"):
        runs_compare._load_manifest(run_dir)


def test_read_jsonl_line_and_row_caps(tmp_path, monkeypatch) -> None:
    path = tmp_path / "rows.jsonl"
    path.write_text('{"a": "' + "x" * 200 + '"}\n', encoding="utf-8")
    monkeypatch.setattr(evaluate, "_MAX_JSONL_LINE_BYTES", 64)
    with pytest.raises(ValueError, match="exceeds"):
        evaluate.read_jsonl(path)

    monkeypatch.setattr(evaluate, "_MAX_JSONL_LINE_BYTES", 16 * 1024 * 1024)
    monkeypatch.setattr(evaluate, "_MAX_JSONL_ROWS", 2)
    path.write_text('{"a": 1}\n{"a": 2}\n{"a": 3}\n', encoding="utf-8")
    with pytest.raises(ValueError, match="exceeds"):
        evaluate.read_jsonl(path)


def test_validate_submission_json_cap(tmp_path, monkeypatch) -> None:
    path = tmp_path / "comparison.json"
    path.write_bytes(b"x" * 5000)
    monkeypatch.setattr(validate_submission, "_MAX_JSON_BYTES", 64)
    with pytest.raises(ValueError, match="exceeds"):
        validate_submission.load_json(path)


DEEP = b"[" * 60000 + b"]" * 60000


def test_deep_json_is_value_error_everywhere(tmp_path) -> None:
    state_path = tmp_path / "run.json"
    state_path.write_bytes(DEEP)
    with pytest.raises(ValueError, match="invalid run-state JSON|must contain a JSON object"):
        _read_json_bounded(state_path)

    input_path = tmp_path / "input.json"
    input_path.write_bytes(DEEP)
    with pytest.raises(ValueError, match="nesting too deep|must contain a JSON object"):
        axiomize_cli._load_object(str(input_path))

    candidates = tmp_path / "candidates.json"
    candidates.write_bytes(DEEP)
    with pytest.raises(ValueError, match="nesting too deep|invalid candidates JSON"):
        reasoning_cli._cmd_select(argparse.Namespace(candidates=candidates))

    shallow = tmp_path / "shallow.json"
    shallow.write_text('{"unexpected": true}', encoding="utf-8")
    with pytest.raises(ValueError, match="invalid candidates JSON"):
        reasoning_cli._cmd_select(argparse.Namespace(candidates=shallow))

    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "manifest.json").write_bytes(DEEP)
    try:
        json.loads(DEEP)
    except RecursionError:
        with pytest.raises(ValueError, match="nesting too deep"):
            runs_compare._load_manifest(run_dir)
    else:
        # Python 3.14's JSON parser accepts the deep list; the manifest
        # loader deliberately treats non-object manifests as empty.
        assert runs_compare._load_manifest(run_dir) == {}

    rows = tmp_path / "rows.jsonl"
    rows.write_bytes(DEEP + b"\n")
    with pytest.raises(ValueError, match="invalid JSON|row must be a JSON object"):
        evaluate.read_jsonl(rows)

    submission = tmp_path / "comparison.json"
    submission.write_bytes(DEEP)
    try:
        json.loads(DEEP)
    except RecursionError:
        with pytest.raises(ValueError, match="invalid JSON"):
            validate_submission.load_json(submission)
    else:
        assert isinstance(validate_submission.load_json(submission), list)


def test_bundle_import_leaves_dest_untouched_on_corrupt_member(tmp_path) -> None:
    bundle = tmp_path / "bundle.zip"
    with zipfile.ZipFile(bundle, "w", compression=zipfile.ZIP_STORED) as archive:
        archive.writestr("first.txt", "a" * 4096)
        archive.writestr("second.txt", "b" * 4096)
    data = bytearray(bundle.read_bytes())
    marker = data.find(b"b" * 64)
    assert marker != -1
    for i in range(marker, marker + 64):
        data[i] ^= 0xFF
    bundle.write_bytes(bytes(data))
    dest = tmp_path / "dest"
    with pytest.raises(Exception):
        import_run(bundle, dest)
    assert not (dest / "first.txt").exists()
    assert not (dest / "second.txt").exists()


def test_bundle_import_cannot_escape_through_preexisting_symlink(tmp_path) -> None:
    dest = tmp_path / "dest"
    outside = tmp_path / "outside"
    dest.mkdir()
    outside.mkdir()
    try:
        (dest / "sub").symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlink creation unavailable on this platform")
    bundle = tmp_path / "bundle.zip"
    with zipfile.ZipFile(bundle, "w") as archive:
        archive.writestr("sub/pwned.txt", "pwned")
        archive.writestr("run.json", "{}")
    with pytest.raises(ValueError, match="escapes"):
        import_run(bundle, dest)
    assert not (outside / "pwned.txt").exists()

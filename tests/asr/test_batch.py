"""`voiceime.asr.batch`の再開と仕上げ（欠けの検出、重複の除去）の確認。ASRは動かさない。"""

import json

import pytest

from voiceime.asr.batch import done_ids, finalize


def _write(path, rows, tail=""):
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows) + tail, encoding="utf-8")


def test_done_ids_ignores_broken_last_line(tmp_path):
    path = tmp_path / "out.jsonl"
    _write(path, [{"id": "a", "hyp": "x"}], tail='{"id": "b", "hy')
    assert done_ids(path) == {"a"}
    assert done_ids(tmp_path / "missing.jsonl") == set()


def test_finalize_orders_by_manifest_and_keeps_last_duplicate(tmp_path):
    path = tmp_path / "out.jsonl"
    _write(path, [{"id": "b", "hyp": "古い"}, {"id": "a", "hyp": "1"}, {"id": "b", "hyp": "新しい"}])
    finalize(path, ["a", "b"])
    assert [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] == [
        {"id": "a", "hyp": "1"},
        {"id": "b", "hyp": "新しい"},
    ]


def test_finalize_stops_when_utterances_are_missing(tmp_path):
    path = tmp_path / "out.jsonl"
    _write(path, [{"id": "a", "hyp": "1"}])
    with pytest.raises(RuntimeError, match="1件が欠けている"):
        finalize(path, ["a", "b"])

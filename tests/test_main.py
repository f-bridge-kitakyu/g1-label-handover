"""CLI のテスト（モックのシナリオを 1 周させる）"""

import json

import pytest

import main
from pipeline import MATCH_CLIP, MISMATCH_CLIP


def test_auto_runs_scenario_and_writes_log(tmp_path, capsys):
    assert main.main(["--auto", "--log-dir", str(tmp_path)]) == 0

    logs = list(tmp_path.glob("*.jsonl"))
    assert len(logs) == 1
    records = [
        json.loads(line) for line in logs[0].read_text(encoding="utf-8").splitlines()
    ]

    # configs/default.yaml のシナリオ: 1 件目だけ一致、残り 4 件は不一致
    assert [r["clip"] for r in records] == [MATCH_CLIP] + [MISMATCH_CLIP] * 4
    assert records[0]["ok"] is True

    out = capsys.readouterr().out
    assert "#1 OK" in out
    assert "#2 NG" in out


def test_real_is_refused_while_motion_is_mock(tmp_path):
    with pytest.raises(SystemExit) as e:
        main.main(["--auto", "--real", "--log-dir", str(tmp_path)])
    assert e.value.code == 2

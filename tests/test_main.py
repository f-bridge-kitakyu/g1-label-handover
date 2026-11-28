"""CLI のテスト（モックのシナリオを 1 周させる）"""

import json

import cv2
import numpy as np
import pytest
import yaml

import main
from perception.mock import MockLabelReader, MockPartDetector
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


def test_auto_with_image_camera_runs_each_image_once(tmp_path, monkeypatch):
    images = tmp_path / "images"
    images.mkdir()
    for name in ["a.png", "b.png", "c.png"]:
        _, data = cv2.imencode(".png", np.zeros((4, 4, 3), dtype=np.uint8))
        data.tofile(images / name)
    label_map = tmp_path / "label_map.yaml"
    label_map.write_text('5: "12"\n', encoding="utf-8")
    config = tmp_path / "images.yaml"
    config.write_text(
        yaml.safe_dump(
            {
                "camera": "images",
                "part_detector": "yolo",
                "label_reader": "paddleocr",
                "motion": "mock",
                "label_map": str(label_map),
                "log_dir": str(tmp_path / "logs"),
                "images": {"dir": str(images)},
            }
        ),
        encoding="utf-8",
    )
    # 本物の YOLO / PaddleOCR の代わりに、決まった結果を返すモックを使う
    monkeypatch.setattr(main, "build_detector", lambda cfg, lm: MockPartDetector(["5", "5", None]))
    monkeypatch.setattr(main, "build_reader", lambda cfg, d: MockLabelReader(["12", "34", "12"]))

    assert main.main(["--config", str(config), "--auto"]) == 0

    logs = list((tmp_path / "logs").glob("*.jsonl"))
    records = [json.loads(line) for line in logs[0].read_text(encoding="utf-8").splitlines()]
    # 画像 3 枚を 1 周: 一致 / ラベル違い / 部品が見つからない
    assert [r["clip"] for r in records] == [MATCH_CLIP, MISMATCH_CLIP, MISMATCH_CLIP]

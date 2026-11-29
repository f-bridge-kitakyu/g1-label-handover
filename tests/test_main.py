"""CLI のテスト（モックのシナリオを 1 周させる）"""

import json
from pathlib import Path

import cv2
import numpy as np
import pytest
import yaml

import main
from perception.mock import MockLabelReader, MockPartDetector
from pipeline import MATCH_CLIP, MISMATCH_CLIP

ROOT = Path(__file__).parent.parent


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


# ---- 実機の設定（configs/g1.yaml）。G1 は使わず、arm_clip.py の代わりを動かす ----


def write_real_config(path, env):
    """configs/g1.yaml のうち、カメラと認識はモック、動作は arm_clip（代わり）にする"""
    cfg = yaml.safe_load((ROOT / "configs" / "g1.yaml").read_text(encoding="utf-8"))
    cfg.update(camera="mock", part_detector="mock", label_reader="mock")
    cfg["label_map"] = str(ROOT / "configs" / "label_map_g1.yaml")
    # 一致 → 右へ押し出す（push_right）、不一致 → 左へ押し戻す（push_left）
    cfg["mock"] = {"scenario": [{"part": "0", "label": "1"}, {"part": "1", "label": "3"}]}
    cfg["arm_clip"].update(env.settings())
    path.write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")
    return str(path)


def test_g1_config_uses_real_parts():
    cfg = yaml.safe_load((ROOT / "configs" / "g1.yaml").read_text(encoding="utf-8"))
    assert (
        cfg["camera"],
        cfg["part_detector"],
        cfg["label_reader"],
        cfg["motion"],
    ) == (
        "unitree_live",
        "yolo",
        "digit",
        "arm_clip",
    )
    label_map = main.load_label_map(main.resolve(cfg["label_map"]))
    # 正解データ IMG_7642: 0 green = 1、1 black = 2、2 white = 3
    assert label_map == {"0": "1", "1": "2", "2": "3"}


def test_g1_perception_builds_without_extra_packages():
    """実機の部品認識・ラベル読み取りは、既定の環境のまま組み立てられる（ultralytics を使わない）"""
    import sys

    cfg = yaml.safe_load((ROOT / "configs" / "g1.yaml").read_text(encoding="utf-8"))
    label_map = main.load_label_map(main.resolve(cfg["label_map"]))
    detector = main.build_detector(cfg, label_map)
    reader = main.build_reader(cfg, detector)
    assert detector.classes == [0, 1, 2]
    assert reader.detector is detector  # 部品の枠の中の付箋を読む
    assert "ultralytics" not in sys.modules


def test_auto_needs_mock_scenario(tmp_path):
    with pytest.raises(SystemExit) as e:
        main.main(
            [
                "--config",
                "configs/g1.yaml",
                "--auto",
                "--real",
                "--log-dir",
                str(tmp_path),
            ]
        )
    assert e.value.code == 2


def test_g1_config_is_refused_without_real(tmp_path):
    with pytest.raises(SystemExit) as e:
        main.main(["--config", "configs/g1.yaml", "--log-dir", str(tmp_path)])
    assert e.value.code == 2


def test_real_run_plays_push_right_then_push_left(hackathon_env, tmp_path, monkeypatch):
    monkeypatch.setattr(main, "confirm_real", lambda: True)
    cfg = write_real_config(tmp_path / "real.yaml", hackathon_env)
    assert main.main(["--config", cfg, "--auto", "--real", "--log-dir", str(tmp_path)]) == 0
    # シナリオ: 一致 → 右へ押し出す（push_right）、不一致 → 左へ押し戻す（push_left）
    assert hackathon_env.played() == ["push_right", "push_left"]


def test_real_run_is_not_started_when_operator_says_no(hackathon_env, tmp_path, monkeypatch):
    monkeypatch.setattr(main, "confirm_real", lambda: False)
    cfg = write_real_config(tmp_path / "real.yaml", hackathon_env)
    assert main.main(["--config", cfg, "--auto", "--real", "--log-dir", str(tmp_path)]) == 1
    assert hackathon_env.played() == []


def test_missing_recording_stops_before_asking(hackathon_env, tmp_path, monkeypatch, capsys):
    def must_not_ask():
        raise AssertionError("記録が無いのに、実機の確認を聞いた")

    monkeypatch.setattr(main, "confirm_real", must_not_ask)
    hackathon_env.remove_clip("push_right")
    cfg = write_real_config(tmp_path / "real.yaml", hackathon_env)
    assert main.main(["--config", cfg, "--auto", "--real", "--log-dir", str(tmp_path)]) == 2
    assert "push_right" in capsys.readouterr().out


def test_motion_error_stops_the_run(hackathon_env, tmp_path, monkeypatch):
    monkeypatch.setattr(main, "confirm_real", lambda: True)
    monkeypatch.setenv("FAKE_ARM_CLIP", "collision")
    cfg = write_real_config(tmp_path / "real.yaml", hackathon_env)
    assert main.main(["--config", cfg, "--auto", "--real", "--log-dir", str(tmp_path)]) == 1
    assert hackathon_env.played() == ["push_right"]  # 1 回目で止まり、2 回目は動かさない


# ---- --dry: 実機の設定のまま、腕だけ動かさない ----


def test_dry_does_not_move_arm_and_judges_as_usual(hackathon_env, tmp_path, monkeypatch, capsys):
    def must_not_ask():
        raise AssertionError("--dry なのに、実機の確認を聞いた")

    monkeypatch.setattr(main, "confirm_real", must_not_ask)
    cfg = write_real_config(tmp_path / "real.yaml", hackathon_env)  # motion: arm_clip
    assert main.main(["--config", cfg, "--auto", "--dry", "--log-dir", str(tmp_path)]) == 0

    assert hackathon_env.played() == []  # 腕の記録は再生しない
    out = capsys.readouterr().out
    assert "[dry]" in out
    assert "#1 OK" in out and "#2 NG" in out  # 判定はふだんどおり
    logs = list(tmp_path.glob("*.jsonl"))
    records = [json.loads(line) for line in logs[0].read_text(encoding="utf-8").splitlines()]
    assert [r["clip"] for r in records] == [MATCH_CLIP, MISMATCH_CLIP]  # 選んだ動作はログに残る


def test_dry_does_not_need_hackathon_env(tmp_path):
    """--dry では腕の再生を組み立てないので、配布環境や記録が無くても動く"""
    cfg = yaml.safe_load((ROOT / "configs" / "g1.yaml").read_text(encoding="utf-8"))
    cfg.update(camera="mock", part_detector="mock", label_reader="mock")
    cfg["label_map"] = str(ROOT / "configs" / "label_map_g1.yaml")
    cfg["mock"] = {"scenario": [{"part": "0", "label": "1"}]}
    cfg["arm_clip"]["env_dir"] = str(tmp_path / "no_such_env")
    path = tmp_path / "real.yaml"
    path.write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")
    assert main.main(["--config", str(path), "--auto", "--dry", "--log-dir", str(tmp_path)]) == 0


def test_dry_and_real_together_are_refused(tmp_path):
    with pytest.raises(SystemExit) as e:
        main.main(["--config", "configs/g1.yaml", "--dry", "--real", "--log-dir", str(tmp_path)])
    assert e.value.code == 2


def test_build_camera_unitree_live():
    from camera.unitree_live import UnitreeLiveCamera

    cfg = {
        "camera": "unitree_live",
        "unitree_live": {"url": "http://127.0.0.1:9/stream"},
    }
    camera = main.build_camera(cfg)
    try:
        assert isinstance(camera, UnitreeLiveCamera)
        assert camera.url == "http://127.0.0.1:9/stream"
    finally:
        camera.close()

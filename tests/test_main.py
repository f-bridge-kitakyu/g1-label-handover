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
    # モックのシナリオは 1 枚 = 1 件なので、多数決と声は使わない（それぞれ別のテストで確かめる）
    cfg.update(vote_seconds=0, announce=False, first_pass=False)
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


def test_step_moves_only_after_operator_confirms(tmp_path, monkeypatch, capsys):
    """--step: 判定を知らせてから、Enter で動かす・n で動かさない"""
    from motion.mock import MockMotionPlayer

    motion = MockMotionPlayer()
    monkeypatch.setattr(main, "build_motion", lambda cfg: motion)
    answers = iter(["", "", "", "n", "q"])  # 1 個目: 判定 → 動かす / 2 個目: 判定 → 動かさない / 終わり
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    assert main.main(["--step", "--log-dir", str(tmp_path)]) == 0
    assert motion.played == [MATCH_CLIP]  # 2 個目は動かしていない
    (log,) = tmp_path.glob("*.jsonl")
    records = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert [(r["clip"], r["moved"]) for r in records] == [(MATCH_CLIP, True), (MISMATCH_CLIP, False)]
    assert all("_image" not in r for r in records)
    images = sorted(p.name for p in (tmp_path / f"{log.stem}_images").glob("*.jpg"))
    assert images == [f"01_{MATCH_CLIP}.jpg", f"02_{MISMATCH_CLIP}.jpg"]
    out = capsys.readouterr().out
    assert "まだ動かしていません" in out and "右へ押し出します" in out and "左へ押し戻します" in out


def test_step_is_refused_with_auto(tmp_path):
    with pytest.raises(SystemExit):
        main.main(["--step", "--auto", "--log-dir", str(tmp_path)])


def test_announce_speaks_before_moving(tmp_path, monkeypatch):
    """設定の announce: true なら、判定を声で知らせてから腕を動かす"""
    from motion.mock import MockMotionPlayer

    order = []

    class Motion(MockMotionPlayer):
        def play(self, clip):
            order.append(("move", clip))

    class FakeSpeaker:
        def __init__(self, *a, **k):
            pass

        def say(self, text):
            order.append(("say", text))

    import camera.live_judge

    monkeypatch.setattr(camera.live_judge, "Speaker", FakeSpeaker)
    monkeypatch.setattr(main, "build_motion", lambda cfg: Motion())
    cfg = yaml.safe_load(open(ROOT / "configs" / "default.yaml", encoding="utf-8"))
    cfg["announce"] = True
    path = tmp_path / "announce.yaml"
    path.write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")
    monkeypatch.chdir(ROOT)
    assert main.main(["--config", str(path), "--auto", "--log-dir", str(tmp_path)]) == 0
    assert order[:4] == [
        ("say", "確認OK。梱包へ送ります。"),
        ("move", MATCH_CLIP),
        ("say", "ラベルが違います。貼り直しに戻します。"),
        ("move", MISMATCH_CLIP),
    ]
    assert ("say", "ラベルを読めません。貼り直しに戻します。") in order
    assert ("say", "部品が見えません。貼り直しに戻します。") in order


def test_g1_config_votes_and_announces_for_the_demo():
    cfg = yaml.safe_load((ROOT / "configs" / "g1.yaml").read_text(encoding="utf-8"))
    assert 0 < cfg["vote_seconds"] <= 5 and cfg["announce"] is True


def test_first_pass_pushes_first_item_right_and_keeps_judgment(tmp_path, monkeypatch, capsys):
    """--first-pass: 1 件目は判定にかかわらず右へ。2 件目からは判定どおり。もとの判定はログに残す"""
    from motion.mock import MockMotionPlayer

    motion = MockMotionPlayer()
    monkeypatch.setattr(main, "build_motion", lambda cfg: motion)
    cfg = yaml.safe_load(open(ROOT / "configs" / "default.yaml", encoding="utf-8"))
    cfg["mock"]["scenario"] = [{"part": "part_B", "label": "LBL-X"}, {"part": "part_B", "label": "LBL-X"}]
    path = tmp_path / "first.yaml"
    path.write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")
    assert main.main(["--config", str(path), "--auto", "--first-pass", "--log-dir", str(tmp_path)]) == 0
    assert motion.played == [MATCH_CLIP, MISMATCH_CLIP]
    (log,) = tmp_path.glob("*.jsonl")
    first, second = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert first["ok"] and first["forced"] == main.FIRST_PASS and first["judged"]["ok"] is False
    assert not second["ok"] and "forced" not in second
    assert "1件目は合格扱い" in capsys.readouterr().out

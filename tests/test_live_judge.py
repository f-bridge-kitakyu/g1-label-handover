"""ライブ映像の判定と声（camera/live_judge.py）のテスト。カメラ・声・画面は使わない"""

import csv

import numpy as np

import g1
from camera.live_judge import NOTHING, Announcer, LiveJudge, draw, main, phrase

NAMES = {"0": "緑", "1": "黒", "2": "白"}
LABEL_MAP = {"0": "1", "1": "2", "2": "3"}


def test_phrase_says_label_part_and_verdict():
    assert phrase("0", "1", True, NAMES) == "1、緑、一致"
    assert phrase("0", "2", False, NAMES) == "2、緑、不一致"
    assert phrase("2", None, False, NAMES) == "白、ラベルが読めません"
    assert phrase(None, "3", False, NAMES) == "3、部品が見えません"
    assert phrase(None, None, False, NAMES) is None
    assert phrase("7", "1", False, NAMES) == "1、部品7、不一致"  # 名前の無い番号


def test_announcer_speaks_once_when_stable():
    a = Announcer(stable=3)
    said = [a.update(k) for k in [("0", "1")] * 5]
    assert said == [False, False, True, False, False]


def test_announcer_waits_while_result_flickers():
    a = Announcer(stable=3)
    keys = [("0", "1"), ("0", None), ("0", "1"), ("0", "1"), ("0", "1")]
    assert [a.update(k) for k in keys] == [False, False, False, False, True]


def test_announcer_speaks_again_after_part_is_removed():
    a = Announcer(stable=2)
    keys = [("0", "1")] * 2 + [NOTHING] * 2 + [("0", "1")] * 2
    assert [a.update(k) for k in keys] == [False, True, False, False, False, True]


def test_announcer_speaks_when_result_changes():
    a = Announcer(stable=2)
    keys = [("0", "1")] * 2 + [("1", "1")] * 2
    assert [a.update(k) for k in keys] == [False, True, False, True]


class FakeDetector:
    def __init__(self, parts):
        self.parts = iter(parts)
        self.box = None

    def detect(self, image):
        part = next(self.parts)
        self.box = None if part is None else [10, 10, 50, 50]
        return part

    def box_for(self, image):
        return self.box


class FakeReader:
    def __init__(self, labels):
        self.labels = iter(labels)

    def read(self, image):
        return next(self.labels)


class FakeSpeaker:
    def __init__(self):
        self.said = []

    def say(self, text):
        self.said.append(text)


def test_live_judge_speaks_and_logs(tmp_path):
    parts = ["0"] * 3 + [None] * 3 + ["1"] * 3
    labels = ["1"] * 3 + [None] * 3 + ["3"] * 3
    speaker = FakeSpeaker()
    log = tmp_path / "live.csv"
    judge = LiveJudge(
        FakeDetector(parts),
        FakeReader(labels),
        LABEL_MAP,
        speaker,
        stable=3,
        log_path=log,
    )
    image = np.zeros((48, 64, 3), np.uint8)
    results = [judge.step(image) for _ in range(9)]
    judge.close()
    assert speaker.said == ["1、緑、一致", "3、黒、不一致"]
    assert results[0]["ok"] and results[0]["box"] == [10, 10, 50, 50]
    assert not results[-1]["ok"] and results[-1]["expected"] == "2"
    rows = list(csv.DictReader(open(log, encoding="utf-8")))
    assert [r["said"] for r in rows if r["said"]] == ["1、緑、一致", "3、黒、不一致"]
    assert len(rows) == 6  # 何も見えないあいだは記録しない


def test_draw_marks_result_without_changing_input():
    image = np.zeros((120, 160, 3), np.uint8)
    result = {
        "part": "0",
        "label": "1",
        "expected": "1",
        "ok": True,
        "box": [20, 30, 60, 80],
    }
    vis = draw(image, result, [0.1, 0.1, 0.9, 0.9], 15.0, 4.0)
    assert vis.shape == image.shape and vis.any() and not image.any()
    assert draw(image, None, None, 0.0, 0.0).shape == image.shape


def test_main_reports_bad_config(capsys):
    cfg = g1.load_settings("configs/g1.yaml")
    cfg["yolo"] = {**cfg["yolo"], "weights": "perception/models/no_such.pt"}
    assert main(["--no-voice"], cfg) == 1
    assert capsys.readouterr().out.strip()


def test_g1_live_is_a_tool():
    import inspect

    assert '"live"' in inspect.getsource(g1.main)

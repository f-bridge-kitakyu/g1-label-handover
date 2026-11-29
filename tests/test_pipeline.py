"""全体の流れのテスト（すべてモックで、ロボットなしで動く）"""

import numpy as np
import pytest

from camera.mock import MockCamera
from motion.mock import MockMotionPlayer
from perception.mock import MockLabelReader, MockPartDetector
from pipeline import MATCH_CLIP, MISMATCH_CLIP, Pipeline

LABEL_MAP = {"part_A": "LBL-A", "part_B": "LBL-B"}


def make_pipeline(parts, labels, camera=None):
    motion = MockMotionPlayer()
    pipeline = Pipeline(
        camera=camera or MockCamera(),
        detector=MockPartDetector(parts),
        reader=MockLabelReader(labels),
        motion=motion,
        label_map=LABEL_MAP,
    )
    return pipeline, motion


def test_match_pushes_right():
    pipeline, motion = make_pipeline(["part_A"], ["LBL-A"])
    result = pipeline.run_once()
    assert result["ok"] is True
    assert result["expected"] == "LBL-A"
    assert motion.played == [MATCH_CLIP]


@pytest.mark.parametrize(
    ("part", "label"),
    [
        ("part_A", "LBL-B"),  # ラベル違い
        ("part_X", "LBL-A"),  # 未知の部品
        (None, "LBL-A"),  # 部品が見つからない
        ("part_A", None),  # ラベルが読めない
    ],
)
def test_mismatch_pushes_left(part, label):
    pipeline, motion = make_pipeline([part], [label])
    result = pipeline.run_once()
    assert result["ok"] is False
    assert motion.played == [MISMATCH_CLIP]


def test_perception_error_pushes_left():
    class BrokenDetector:
        def detect(self, image):
            raise RuntimeError("model crashed")

    pipeline, motion = make_pipeline(["part_A"], ["LBL-A"])
    pipeline.detector = BrokenDetector()
    result = pipeline.run_once()
    assert result["part"] is None
    assert motion.played == [MISMATCH_CLIP]


def test_camera_error_does_not_move():
    class BrokenCamera:
        def capture(self):
            raise RuntimeError("camera disconnected")

    pipeline, motion = make_pipeline(["part_A"], ["LBL-A"], camera=BrokenCamera())
    with pytest.raises(RuntimeError):
        pipeline.run_once()
    assert motion.played == []


def test_mock_results_go_in_order():
    pipeline, motion = make_pipeline(["part_A", "part_B"], ["LBL-A", "LBL-X"])
    pipeline.run_once()
    pipeline.run_once()
    assert motion.played == [MATCH_CLIP, MISMATCH_CLIP]


# ---- 多数決（vote_s） ----


class _SeqDetector:
    def __init__(self, parts):
        self.parts = iter(parts)

    def detect(self, image):
        return next(self.parts)


class _SeqReader:
    def __init__(self, labels):
        self.labels = iter(labels)

    def read(self, image):
        return next(self.labels)


class _CountCamera:
    def __init__(self, n):
        self.left = n

    def capture(self):
        import time as _t

        _t.sleep(0.01)
        return np.zeros((4, 4, 3), np.uint8)


def _vote(parts, labels, vote_s=0.5):
    from motion.mock import MockMotionPlayer

    motion = MockMotionPlayer()
    p = Pipeline(_CountCamera(len(parts)), _SeqDetector(parts), _SeqReader(labels), motion, {"0": "1", "1": "2"}, vote_s=vote_s)
    return p, motion


def test_vote_picks_most_common_judgment(monkeypatch):
    import pipeline as pl

    clock = iter([0.0] + [0.1 * i for i in range(1, 10)])
    monkeypatch.setattr(pl.time, "monotonic", lambda: next(clock))
    p, motion = _vote(["0", "0", "1", "0", "0"], ["1", None, "2", "1", "1"], vote_s=0.45)
    r = p.run_once()
    assert (r["part"], r["label"], r["ok"]) == ("0", "1", True)
    assert r["votes"] == {"0/1": 3, "0/-": 1, "1/2": 1}
    assert motion.played == [MATCH_CLIP]


def test_vote_without_majority_is_not_packed(monkeypatch):
    import pipeline as pl

    clock = iter([0.0] + [0.1 * i for i in range(1, 10)])
    monkeypatch.setattr(pl.time, "monotonic", lambda: next(clock))
    p, motion = _vote(["0", "0", "1", "1", "1"], ["1", "1", "2", "3", None], vote_s=0.45)
    r = p.run_once()
    assert r["label"] is None and not r["ok"]  # 2/5 しか無い → 迷った → 左へ
    assert motion.played == [MISMATCH_CLIP]


def test_no_vote_uses_one_frame():
    p, motion = _vote(["0"], ["1"], vote_s=0.0)
    r = p.run_once()
    assert r["ok"] and "votes" not in r

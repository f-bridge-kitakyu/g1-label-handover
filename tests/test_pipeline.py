"""全体の流れのテスト（すべてモックで、ロボットなしで動く）"""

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

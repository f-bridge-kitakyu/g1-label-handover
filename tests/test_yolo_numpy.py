"""チームで学習した YOLO を NumPy で動かす部分のテスト（torch・ultralytics は使わない）"""

import io
import pickle
import pickletools
import sys
import zipfile
from pathlib import Path

import numpy as np
import pytest

from perception.yolo_detector import YoloPartDetector, class_ids_from_label_map
from perception.yolo_numpy import (
    NumpyYoloModel,
    Yolo,
    decode,
    letterbox,
    load_checkpoint,
)
from verification.verify import load_label_map

ROOT = Path(__file__).parent.parent
WEIGHTS = ROOT / "perception" / "models" / "parts_yolo11n.pt"
CLASSES = ["green", "black", "white"]  # 学習したときの番号の順（0, 1, 2）


def test_repo_weights_match_label_map():
    """重みの種類（green / black / white）と、実機の紐づけ定義の class_id がそろっている"""
    net = Yolo(WEIGHTS)
    assert net.names == CLASSES
    label_map = load_label_map(ROOT / "configs" / "label_map_g1.yaml")
    assert class_ids_from_label_map(label_map) == [0, 1, 2]


def test_repo_weights_contain_only_torch_and_ultralytics_parts():
    """重みの中で呼び出されるのは torch・ultralytics の部品だけ（中身は開かずに確かめる）"""
    with zipfile.ZipFile(WEIGHTS) as z:
        data = z.read(next(n for n in z.namelist() if n.endswith("data.pkl")))
    refs = {
        arg.split()[0]
        for op, arg, _ in pickletools.genops(io.BytesIO(data))
        if op.name == "GLOBAL"
    }
    allowed = {"torch", "ultralytics", "collections", "__builtin__"}
    assert all(r.split(".")[0] in allowed for r in refs)


def test_safe_loader_refuses_code(tmp_path):
    """重みに、許可していないもの（コードを動かす部品）が入っていたら読み込まない"""

    class Evil:
        def __reduce__(self):
            import os

            return (os.system, ("echo hacked",))

    bad = tmp_path / "bad.pt"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("archive/data.pkl", pickle.dumps({"model": Evil()}))
    with pytest.raises(pickle.UnpicklingError, match="許可していない"):
        load_checkpoint(bad)


def test_numpy_output_has_yolo_shape():
    out = Yolo(WEIGHTS)(np.zeros((3, 480, 640), np.float32))
    # 4 + 3 種類。枠の候補は 8・16・32 画素ごと: 60x80 + 30x40 + 15x20
    assert out.shape == (1, 7, 60 * 80 + 30 * 40 + 15 * 20)
    assert np.isfinite(out).all()


def test_detector_numpy_backend_runs_without_ultralytics():
    detector = YoloPartDetector(
        str(WEIGHTS), classes=[0, 1, 2], min_confidence=0.01, backend="numpy"
    )
    part = detector.detect(np.full((480, 640, 3), 120, np.uint8))
    assert part is None or part in {"0", "1", "2"}
    assert "ultralytics" not in sys.modules and "torch" not in sys.modules


def test_unknown_backend_is_refused():
    with pytest.raises(ValueError, match="backend"):
        YoloPartDetector(str(WEIGHTS), backend="tpu")


def test_letterbox_keeps_ratio_and_pads_to_stride():
    boxed, scale, pad = letterbox(np.zeros((480, 640, 3), np.uint8), 640)
    assert boxed.shape == (480, 640, 3) and (scale, pad) == (1.0, (0, 0))
    boxed, scale, pad = letterbox(np.zeros((1000, 1000, 3), np.uint8), 640)
    assert boxed.shape == (640, 640, 3) and scale == 0.64


def test_decode_returns_boxes_in_image_pixels_and_filters_classes():
    out = np.zeros((1, 7, 2), np.float32)
    # 並び: cx, cy, w, h（入力の画素）, green, black, white
    out[0, :, 0] = [320, 240, 100, 50, 0.1, 0.9, 0.0]
    out[0, :, 1] = [100, 100, 10, 10, 0.8, 0.1, 0.3]
    found = decode(out, 0.5, 0.5, (0, 0))
    assert [(c, round(p, 2)) for c, p, _ in found] == [(1, 0.9), (0, 0.8)]
    assert found[0][2] == pytest.approx([540, 430, 740, 530])  # 倍率 0.5 を戻す
    only_green = decode(out, 0.5, 1.0, (0, 0), classes=[0])
    assert [c for c, _, _ in only_green] == [0]


class FakeModel:
    """NumpyYoloModel・ultralytics の YOLO の代わり（predict の結果を決めておく）"""

    def __init__(self, found):
        self.found = found

    def predict(self, image, **kwargs):
        from perception.yolo_numpy import _Result

        return [_Result(self.found, dict(enumerate(CLASSES)))]


def make_detector(found, roi=None):
    detector = YoloPartDetector.__new__(YoloPartDetector)  # 本物のモデルは読み込まない
    detector._model, detector.classes, detector.min_confidence = (
        FakeModel(found),
        None,
        0.5,
    )
    detector.roi = roi
    detector._last_image = detector._last_box = None
    return detector


def test_roi_ignores_parts_outside_inspection_position():
    # 左上に押し出したあとの白い部品（確か）、検査位置（中央）に黒い部品
    found = [(2, 0.95, [10, 10, 60, 60]), (1, 0.8, [300, 220, 340, 260])]
    image = np.zeros((480, 640, 3), np.uint8)
    assert make_detector(found).detect(image) == "2"
    detector = make_detector(found, roi=[0.3, 0.3, 0.7, 0.7])
    assert detector.detect(image) == "1"
    assert detector.box_for(image) == [300, 220, 340, 260]


def test_numpy_model_predict_has_ultralytics_shape():
    result = NumpyYoloModel(WEIGHTS).predict(
        np.zeros((240, 320, 3), np.uint8), conf=0.01
    )[0]
    assert result.names == dict(enumerate(CLASSES))
    assert result.boxes.xyxy.shape[1:] == (4,)
    assert len(result.boxes.cls) == len(result.boxes.conf) == len(result.boxes.xyxy)

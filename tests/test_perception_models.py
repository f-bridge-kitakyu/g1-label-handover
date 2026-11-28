"""YOLO / PaddleOCR まわりのテスト（モデルは読み込まない。結果の選び方と切り抜きだけを確かめる）"""

import numpy as np
import pytest

from perception.paddle_ocr_reader import PaddleOcrLabelReader, crop_box, pick_label_number
from perception.yolo_detector import YoloPartDetector, best_detection, class_ids_from_label_map

# ---- YOLO ----


def test_best_detection_picks_most_confident():
    found = best_detection([0.0, 5.0], [0.6, 0.9], [[0, 0, 10, 10], [1.4, 2.6, 30, 40]])
    assert found == ("5", [1, 3, 30, 40])


def test_best_detection_without_detections_is_none():
    assert best_detection([], [], []) is None


def test_class_ids_from_label_map():
    assert class_ids_from_label_map({"39": "34", "5": "12"}) == [5, 39]


def test_class_ids_from_label_map_rejects_part_names():
    with pytest.raises(ValueError):
        class_ids_from_label_map({"part_A": "LBL-A"})


class FakeYoloModel:
    """ultralytics の YOLO の代わり。predict() の回数を数える"""

    def __init__(self, cls, conf, xyxy):
        self.boxes = type("Boxes", (), {})()
        self.boxes.cls, self.boxes.conf, self.boxes.xyxy = (np.array(v) for v in (cls, conf, xyxy))
        self.calls = 0

    def predict(self, image, **kwargs):
        self.calls += 1
        return [self]


def make_detector(model):
    detector = YoloPartDetector.__new__(YoloPartDetector)  # 本物のモデルは読み込まない
    detector._model, detector.classes, detector.min_confidence = model, None, 0.5
    detector._last_image = detector._last_box = None
    return detector


def test_box_for_reuses_last_detect():
    model = FakeYoloModel([5.0], [0.9], [[10.0, 20.0, 30.0, 40.0]])
    detector = make_detector(model)
    image = np.zeros((50, 50, 3), dtype=np.uint8)
    assert detector.detect(image) == "5"
    assert detector.box_for(image) == [10, 20, 30, 40]
    assert model.calls == 1  # 同じ画像なら検出し直さない
    detector.box_for(image.copy())
    assert model.calls == 2  # 違う画像なら検出し直す


def test_box_for_without_part_is_none():
    detector = make_detector(FakeYoloModel([], [], np.zeros((0, 4))))
    assert detector.box_for(np.zeros((5, 5, 3), dtype=np.uint8)) is None


# ---- PaddleOCR ----


def test_crop_box_adds_margin_inside_image():
    image = np.arange(100).reshape(10, 10)
    assert crop_box(image, [3, 4, 5, 6], margin=1).shape == (4, 4)
    assert crop_box(image, [0, 0, 10, 10], margin=5).shape == (10, 10)  # はみ出さない


def test_pick_label_number_picks_largest_digits():
    texts = ["12", "10", "EMT"]
    scores = [1.0, 1.0, 1.0]
    boxes = [[0, 0, 100, 80], [0, 0, 30, 25], [0, 0, 200, 100]]  # 文字の大きさ: 12 > 10。EMT は数字ではない
    assert pick_label_number(texts, scores, boxes, 0.5) == "12"


def test_pick_label_number_ignores_low_confidence_and_non_digits():
    texts = ["12", "No.34", " 56 "]
    scores = [0.3, 0.9, 0.8]
    boxes = [[0, 0, 100, 100]] * 3
    assert pick_label_number(texts, scores, boxes, 0.5) == "56"


def test_pick_label_number_without_digits_is_none():
    assert pick_label_number(["EMT"], [1.0], [[0, 0, 10, 10]], 0.5) is None
    assert pick_label_number([], [], [], 0.5) is None


class FakeDetector:
    def __init__(self, box):
        self.box = box

    def box_for(self, image):
        return self.box


class FakeOcr:
    """PaddleOCR の代わり。渡された画像の大きさを覚えて、決まった結果を返す"""

    def __init__(self):
        self.shapes = []

    def predict(self, image):
        self.shapes.append(image.shape)
        return [{"rec_texts": ["12"], "rec_scores": [0.99], "rec_boxes": [[0, 0, 5, 5]]}]


def make_reader(box):
    reader = PaddleOcrLabelReader.__new__(PaddleOcrLabelReader)  # 本物のモデルは読み込まない
    reader.detector, reader.min_confidence, reader.margin = FakeDetector(box), 0.5, 0
    reader._ocr = FakeOcr()
    return reader


def test_read_crops_part_box():
    reader = make_reader([10, 20, 40, 60])
    assert reader.read(np.zeros((100, 100, 3), dtype=np.uint8)) == "12"
    assert reader._ocr.shapes == [(40, 30, 3)]  # 部品の枠だけを OCR に渡す


def test_read_without_part_is_none():
    reader = make_reader(None)
    assert reader.read(np.zeros((100, 100, 3), dtype=np.uint8)) is None
    assert reader._ocr.shapes == []  # 部品がなければ OCR しない

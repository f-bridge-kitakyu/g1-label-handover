"""ラベル（水色の付箋の手書きの番号）の読み取りのテスト（G1 は使わず、作った画像で確かめる）"""

import json
from pathlib import Path

import cv2
import numpy as np
import pytest

from perception import digit_label_reader
from perception.digit_label_reader import DigitLabelReader

ROOT = Path(__file__).parent.parent
NOTE_BGR = (230, 190, 60)  # 水色の付箋（BGR）


def scene(digits, angle=0.0, size=(480, 640)):
    """木の机の上に、番号を書いた水色の付箋を並べた画像。digits: [(番号, (x, y)), ...]"""
    img = np.full((*size, 3), (90, 140, 180), np.uint8)
    for text, (x, y) in digits:
        note = np.full((110, 110, 3), NOTE_BGR, np.uint8)
        if text:
            cv2.putText(
                note, text, (25, 90), cv2.FONT_HERSHEY_SIMPLEX, 3.0, (40, 40, 40), 9
            )
        if angle:
            m = cv2.getRotationMatrix2D((55, 55), angle, 1.0)
            note = cv2.warpAffine(note, m, (110, 110), borderValue=(90, 140, 180))
        img[y : y + 110, x : x + 110] = note
    return img


@pytest.fixture
def templates(tmp_path):
    """作った画像から 1・2・3 の見本を登録する"""
    path = tmp_path / "digits.json"
    for d in "123":
        img_path = tmp_path / f"learn_{d}.png"
        cv2.imwrite(str(img_path), scene([(d, (260, 180))]))
        assert (
            digit_label_reader.main(
                ["--templates", str(path), "--learn", d, str(img_path)]
            )
            == 0
        )
    return path


@pytest.mark.parametrize("digit", ["1", "2", "3"])
def test_reads_each_digit(templates, digit):
    assert DigitLabelReader(str(templates)).read(scene([(digit, (100, 100))])) == digit


def test_reads_tilted_note(templates):
    assert (
        DigitLabelReader(str(templates)).read(scene([("2", (300, 200))], angle=20))
        == "2"
    )


def test_returns_none_without_note(templates):
    reader = DigitLabelReader(str(templates))
    assert reader.read(scene([])) is None
    assert reader.last == {"note": None}


def test_returns_none_for_blank_note(templates):
    assert DigitLabelReader(str(templates)).read(scene([("", (200, 200))])) is None


def test_roi_ignores_notes_outside(templates):
    img = scene([("1", (20, 20)), ("3", (400, 300))])
    # 検査位置（右下）の付箋だけを読む。左上の付箋は、押し出したあとの部品のもの
    assert DigitLabelReader(str(templates), roi=[0.5, 0.5, 1.0, 1.0]).read(img) == "3"
    assert DigitLabelReader(str(templates), roi=[0.0, 0.0, 0.4, 0.4]).read(img) == "1"


def test_repo_templates_have_three_digits():
    data = json.loads(
        (ROOT / "perception" / "models" / "label_digits.json").read_text("utf-8")
    )
    assert sorted(data["digits"]) == ["1", "2", "3"]
    assert all(len(t) == 28 * 28 for temps in data["digits"].values() for t in temps)
    DigitLabelReader()  # 初期値の見本で読み込める


def test_learn_photo_numbers_notes_from_top(tmp_path):
    photo = tmp_path / "photo.png"
    cv2.imwrite(
        str(photo),
        scene(
            [("1", (260, 20)), ("2", (260, 180)), ("3", (260, 340))], size=(480, 640)
        ),
    )
    path = tmp_path / "digits.json"
    assert (
        digit_label_reader.main(["--templates", str(path), "--learn-photo", str(photo)])
        == 0
    )
    reader = DigitLabelReader(str(path))
    for d, pos in (("1", (50, 50)), ("2", (300, 300)), ("3", (450, 100))):
        assert reader.read(scene([(d, pos)])) == d


def test_cli_test_prints_label(templates, tmp_path, capsys):
    img = tmp_path / "check.png"
    cv2.imwrite(str(img), scene([("3", (100, 100))]))
    assert (
        digit_label_reader.main(["--templates", str(templates), "--test", str(img)])
        == 0
    )
    assert "ラベル 3" in capsys.readouterr().out


class FakeDetector:
    """部品認識の代わり。部品の枠を返す"""

    def __init__(self, box):
        self.box = box

    def box_for(self, image):
        return self.box


def test_reads_note_inside_part_box(templates):
    # 2 枚の付箋のうち、部品の枠（右下）の中の付箋だけを読む
    img = scene([("1", (20, 20)), ("3", (400, 300))])
    reader = DigitLabelReader(
        str(templates), detector=FakeDetector([380, 280, 530, 430])
    )
    assert reader.read(img) == "3"
    reader = DigitLabelReader(str(templates), detector=FakeDetector([0, 0, 150, 150]))
    assert reader.read(img) == "1"


def test_without_part_box_is_none(templates):
    reader = DigitLabelReader(str(templates), detector=FakeDetector(None))
    assert reader.read(scene([("2", (200, 200))])) is None


def test_ignores_marks_on_crumpled_note_edge(templates):
    """付箋のふちのしわ・下の紙（字ではない印）があっても、字だけで読む（11/29 の緑の部品の「1」）"""
    img = scene([("1", (200, 150))])
    # 付箋の右上のふちに、しわの影のような印を 2 つ付ける（前のしくみでは読めなかった）
    cv2.rectangle(img, (285, 157), (302, 170), (120, 110, 90), -1)
    cv2.rectangle(img, (292, 175), (303, 190), (120, 110, 90), -1)
    reader = DigitLabelReader(str(templates), min_score=0.7, min_margin=0.1)
    assert reader.read(img) == "1"


def test_drop_edge_marks_keeps_the_digit():
    """字（いちばん大きな線）は、付箋のふちに触れていても消さない"""
    ink = np.zeros((40, 40), np.uint8)
    ink[5:35, 18:22] = 255  # 字の線（上のふちまで届く）
    ink[2:5, 33:37] = 255  # ふちの印
    inside = np.zeros((40, 40), bool)
    inside[2:38, 2:38] = True
    n, labels, stats, _ = cv2.connectedComponentsWithStats(ink)
    digit_label_reader.drop_edge_marks(ink, labels, stats, inside, 40)
    assert ink[5:35, 18:22].all() and not ink[2:5, 33:37].any()

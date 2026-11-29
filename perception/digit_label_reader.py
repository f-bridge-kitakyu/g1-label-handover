"""ラベル（水色の付箋に手書きした番号）を読む

付箋の中の字（インク）を取り出し、見本の字と比べて、いちばん近い番号を返す。
自信がないとき（似た番号が 2 つある、字が見つからない）は None を返す（= 不一致で左へ）。
Day1 の judge_push.py で実機の頭部カメラで使った読み方を、そのまま移したもの。

見本: perception/models/label_digits.json（正解の写真から登録した 1・2・3 の字の形）
付箋の傾きは ±40 度まで読む（上下逆さは読まない。2 と 3 などを取り違えないため）。

見本の登録と確かめ（G1 は使わない。画像は pixi run live の s キーで保存できる）:
    pixi run python -m perception.digit_label_reader --test 画像.jpg
    pixi run python -m perception.digit_label_reader --learn 1 画像.jpg   # 付箋が 1 枚写った画像を、番号 1 として足す
    pixi run python -m perception.digit_label_reader --learn-photo 正解の写真.jpg --rotate ccw
        # 付箋が上から 1・2・3 の順に写った写真から、見本を作り直す（--rotate で頭部カメラの向きにそろえる）
"""

import argparse
import json
import logging
import math
import sys
from pathlib import Path

import cv2
import numpy as np

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TEMPLATES = "perception/models/label_digits.json"
SZ = 28  # 字を比べるときの大きさ（画素）
ROT_RANGE = 40  # 付箋の傾きは ±40 度まで
ROTATE = {
    "none": None,
    "ccw": cv2.ROTATE_90_COUNTERCLOCKWISE,
    "cw": cv2.ROTATE_90_CLOCKWISE,
    "180": cv2.ROTATE_180,
}


def resolve(path: str | Path) -> Path:
    p = Path(path).expanduser()
    return p if p.is_absolute() else ROOT / p


def blue_mask(bgr: np.ndarray) -> np.ndarray:
    """水色の付箋の所"""
    h, s, v = cv2.split(cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV))
    return (h >= 88) & (h <= 112) & (s >= 90) & (v >= 120)


def roi_box(roi, shape) -> tuple[int, int, int, int]:
    """roi（画像の幅・高さに対する割合 [x0, y0, x1, y1]）を画素にする。None なら画像全体"""
    h, w = shape[:2]
    x0, y0, x1, y1 = roi or (0.0, 0.0, 1.0, 1.0)
    return (
        int(x0 * w),
        int(y0 * h),
        max(int(x0 * w) + 1, int(x1 * w)),
        max(int(y0 * h) + 1, int(y1 * h)),
    )


def find_notes(
    bgr: np.ndarray, roi=None, min_area_ratio: float = 0.0005
) -> list[tuple]:
    """roi の中の付箋を、大きい順に返す。戻り値: [(x, y, w, h), ...]（画像全体の座標）"""
    x0, y0, x1, y1 = roi_box(roi, bgr.shape)
    blue = blue_mask(bgr[y0:y1, x0:x1]).astype(np.uint8) * 255
    blue = cv2.morphologyEx(blue, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    cnts, _ = cv2.findContours(blue, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    min_px = min_area_ratio * bgr.shape[0] * bgr.shape[1]
    notes = [c for c in cnts if cv2.contourArea(c) >= max(min_px, 30)]
    notes.sort(key=cv2.contourArea, reverse=True)
    return [(x + x0, y + y0, w, h) for x, y, w, h in map(cv2.boundingRect, notes)]


def note_ink(frame: np.ndarray, rect) -> np.ndarray | None:
    """付箋の中で、まわりの色と違う所（＝字のインク）を取り出す"""
    x, y, w, h = rect
    x0, y0 = max(0, x - 4), max(0, y - 4)
    crop = frame[y0 : y + h + 4, x0 : x + w + 4]
    blue = blue_mask(crop).astype(np.uint8) * 255
    cnts, _ = cv2.findContours(blue, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not cnts:
        return None
    # 付箋の外形を塗りつぶす（字の穴は埋まる。ちぎった付箋のふちのへこみは入れない）
    inside = np.zeros_like(blue)
    cv2.drawContours(inside, [max(cnts, key=cv2.contourArea)], -1, 255, -1)
    k = max(3, int(min(w, h) * 0.06)) | 1  # 付箋のふち（影・折れ）は除く
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    inside = cv2.erode(inside, kernel, iterations=2) > 0
    if inside.sum() < 50:
        return None
    lab = cv2.cvtColor(crop, cv2.COLOR_BGR2LAB)
    around = cv2.medianBlur(lab, 9).astype(np.float32)
    d = np.linalg.norm(lab.astype(np.float32) - around, axis=2)
    vals = d[inside]
    med = float(np.median(vals))
    thr = max(8.0, med + 3.5 * 1.4826 * float(np.median(np.abs(vals - med))))
    # 太い字は、すぐまわりと比べると線の内側が消えるので、付箋全体の色との差でも拾う
    note_color = np.median(lab[inside].astype(np.float32), axis=0)
    g = np.linalg.norm(lab.astype(np.float32) - note_color, axis=2)
    gv = g[inside]
    gmed = float(np.median(gv))
    gthr = max(25.0, gmed + 5.0 * 1.4826 * float(np.median(np.abs(gv - gmed))))
    ink = (inside & ((d > thr) | (g > gthr))).astype(np.uint8) * 255
    n, lab_i, stats, _ = cv2.connectedComponentsWithStats(ink)
    if n > 1:  # 小さな点（ごみ）は除く。字のいちばん大きな線の 15% 未満は捨てる
        big = stats[1:, cv2.CC_STAT_AREA].max()
        for i in range(1, n):
            if stats[i, cv2.CC_STAT_AREA] < max(4, 0.15 * big):
                ink[lab_i == i] = 0
    if n > 2:
        drop_edge_marks(ink, lab_i, stats, inside, max(w, h))
    return ink


def drop_edge_marks(ink, labels, stats, inside, size: int) -> None:
    """字（いちばん大きな線）以外で、付箋のふちに触れる所・字から離れた所を消す

    しわの寄った付箋や、下に重なった紙のふちが、字のインクに見えることがある（11/29 の緑の部品の「1」）。
    """
    main = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    edge = inside & ~(cv2.erode(inside.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0)
    mx, my, mw, mh = stats[main, :4]
    reach = 0.25 * size
    for i in range(1, len(stats)):
        if i == main or not ink[labels == i].any():
            continue
        x, y, w, h = stats[i, :4]
        gap = max(mx - (x + w), x - (mx + mw), my - (y + h), y - (my + mh), 0)
        if gap > reach or (edge & (labels == i)).any():
            ink[labels == i] = 0


def ink_vector(ink: np.ndarray) -> np.ndarray | None:
    """字の形を、大きさをそろえた 28x28 の数の並びにする"""
    ys, xs = np.nonzero(ink)
    if len(xs) < 12:
        return None
    c = ink[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1]
    side = max(c.shape) + 4
    sq = np.zeros((side, side), np.uint8)
    oy, ox = (side - c.shape[0]) // 2, (side - c.shape[1]) // 2
    sq[oy : oy + c.shape[0], ox : ox + c.shape[1]] = c
    small = cv2.resize(sq, (SZ, SZ), interpolation=cv2.INTER_AREA).astype(np.float32)
    v = cv2.GaussianBlur(small, (3, 3), 0)
    v -= v.mean()
    nrm = float(np.linalg.norm(v))
    return (v / nrm).ravel() if nrm > 0 else None


def rotated_vectors(ink: np.ndarray, step: int = 10) -> list[np.ndarray]:
    """付箋が少し傾いていてもよいように、字を少しずつ回した形を作る"""
    ys, xs = np.nonzero(ink)
    if len(xs) < 12:
        return []
    c = ink[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1]
    side = int(math.hypot(*c.shape)) + 6
    sq = np.zeros((side, side), np.uint8)
    oy, ox = (side - c.shape[0]) // 2, (side - c.shape[1]) // 2
    sq[oy : oy + c.shape[0], ox : ox + c.shape[1]] = c
    out = []
    for ang in range(-ROT_RANGE, ROT_RANGE + 1, step):
        m = cv2.getRotationMatrix2D((side / 2, side / 2), ang, 1.0)
        rotated = cv2.warpAffine(sq, m, (side, side))
        v = ink_vector((rotated > 100).astype(np.uint8) * 255)
        if v is not None:
            out.append(v)
    return out


def match_digit(ink, digits: dict, min_score: float = 0.5, min_margin: float = 0.06):
    """戻り値: (番号の文字 or None, いちばん近い度合い, 2 番目との差)"""
    if ink is None or not digits:
        return None, 0.0, 0.0
    best: dict[str, float] = {}
    for v in rotated_vectors(ink):
        for label, temps in digits.items():
            for t in temps:
                best[label] = max(
                    best.get(label, -1.0), float(np.dot(v, np.float32(t)))
                )
    if not best:
        return None, 0.0, 0.0
    ranked = sorted(best.items(), key=lambda kv: -kv[1])
    label, score = ranked[0]
    margin = score - (ranked[1][1] if len(ranked) > 1 else 0.0)
    ok = score >= min_score and margin >= min_margin
    return (label if ok else None), score, margin


class DigitLabelReader:
    def __init__(
        self,
        templates: str = DEFAULT_TEMPLATES,
        detector=None,
        margin: int = 20,
        roi=None,
        min_score: float = 0.5,
        min_margin: float = 0.06,
    ):
        """templates: 見本の字
        detector: 部品の枠をくれるもの（YoloPartDetector.box_for）。あれば、部品の枠の中の付箋を読む。
                  部品が見つからない（枠がない）ときは、読めない扱い（None）にする
        margin: 部品の枠より何 px 外側まで付箋を探すか
        roi: detector がないとき、付箋を探す範囲（画像に対する割合 [x0, y0, x1, y1]）
        min_score / min_margin: これより低い・差が小さいときは「読めない」（None）
        """
        self.path = resolve(templates)
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.digits = data.get("digits", {})
        if not self.digits:
            raise ValueError(
                f"見本の字がありません: {self.path}（--learn で登録してください）"
            )
        self.detector, self.margin, self.roi = detector, margin, roi
        self.min_score, self.min_margin = min_score, min_margin
        self.last: dict = {}

    def _notes(self, image: np.ndarray) -> list[tuple]:
        if self.detector is None or not hasattr(self.detector, "box_for"):
            return find_notes(image, self.roi)
        box = self.detector.box_for(image)
        if box is None:  # 部品が見つからない
            return []
        h, w = image.shape[:2]
        x1, y1 = max(0, int(box[0]) - self.margin), max(0, int(box[1]) - self.margin)
        x2, y2 = min(w, int(box[2]) + self.margin), min(h, int(box[3]) + self.margin)
        if x2 <= x1 or y2 <= y1:
            return []
        crop_roi = (x1 / w, y1 / h, x2 / w, y2 / h)
        return find_notes(image, crop_roi)

    def read(self, image: np.ndarray) -> str | None:
        notes = self._notes(image)
        if not notes:
            self.last = {"note": None}
            return None
        rect = notes[0]  # いちばん大きい付箋（部品のラベル）
        label, score, margin = match_digit(
            note_ink(image, rect), self.digits, self.min_score, self.min_margin
        )
        self.last = {"note": rect, "score": score, "margin": margin, "label": label}
        if label is None:
            logger.info(
                "ラベルを読めません（近さ %.2f、2 番目との差 %.2f）", score, margin
            )
        return label


# ---- 見本の登録 ----


def vector_of(image: np.ndarray, rect, rotate=None) -> list[float] | None:
    ink = note_ink(image, rect)
    if ink is None:
        return None
    if rotate is not None:
        ink = cv2.rotate(ink, rotate)
    v = ink_vector(ink)
    return None if v is None else [round(float(x), 4) for x in v]


def learn_photo(path: Path, rotate) -> dict:
    """付箋が上から 1・2・3 の順に写った写真から、見本を作る"""
    image = cv2.imread(str(path))
    if image is None:
        raise ValueError(f"画像を開けません: {path}")
    s = 960 / max(image.shape[:2])
    image = cv2.resize(image, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    notes = sorted(find_notes(image), key=lambda r: r[1])
    digits: dict[str, list] = {}
    for k, rect in enumerate(notes, 1):
        v = vector_of(image, rect, rotate)
        if v is not None:
            digits.setdefault(str(k), []).append(v)
    return {"digits": digits}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="ラベル（付箋の手書きの番号）を読む・見本を登録する"
    )
    parser.add_argument(
        "--templates", default=DEFAULT_TEMPLATES, help="見本の字のファイル"
    )
    parser.add_argument("--test", nargs="+", metavar="画像", help="画像のラベルを読む")
    parser.add_argument(
        "--learn",
        nargs=2,
        metavar=("番号", "画像"),
        help="付箋が 1 枚写った画像を、その番号の見本に足す",
    )
    parser.add_argument(
        "--learn-photo",
        metavar="写真",
        help="付箋が上から 1・2・3 の写真から、見本を作り直す",
    )
    parser.add_argument(
        "--rotate", choices=ROTATE, default="none", help="見本にする前に回す向き"
    )
    args = parser.parse_args(argv)
    path = resolve(args.templates)
    try:
        if args.learn_photo:
            data = learn_photo(Path(args.learn_photo), ROTATE[args.rotate])
            counts = {k: len(v) for k, v in data["digits"].items()}
            if not counts:
                raise ValueError("写真の中に、付箋が見つかりません")
            path.write_text(json.dumps(data), encoding="utf-8")
            print(f"見本を作り直しました: {path}（{counts}）")
        if args.learn:
            label, img_path = args.learn
            image = cv2.imread(img_path)
            if image is None:
                raise ValueError(f"画像を開けません: {img_path}")
            notes = find_notes(image)
            if not notes:
                raise ValueError("画像の中に、付箋が見つかりません")
            v = vector_of(image, notes[0], ROTATE[args.rotate])
            if v is None:
                raise ValueError("付箋の中に、字が見つかりません")
            data = (
                json.loads(path.read_text(encoding="utf-8"))
                if path.exists()
                else {"digits": {}}
            )
            data.setdefault("digits", {}).setdefault(label, []).append(v)
            path.write_text(json.dumps(data), encoding="utf-8")
            print(
                f"番号 {label} の見本を足しました（{len(data['digits'][label])} 個）: {path}"
            )
        for img_path in args.test or []:
            image = cv2.imread(img_path)
            if image is None:
                raise ValueError(f"画像を開けません: {img_path}")
            reader = DigitLabelReader(str(path))
            label = reader.read(image)
            info = reader.last
            print(
                f"{img_path}: ラベル {label}"
                + (
                    f"（近さ {info['score']:.2f}、2 番目との差 {info['margin']:.2f}）"
                    if "score" in info
                    else "（付箋が見つかりません）"
                )
            )
    except ValueError as e:
        print(e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

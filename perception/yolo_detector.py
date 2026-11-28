"""部品認識（YOLO）: 学習済みモデルで部品を検出し、class_id を返す

部品ではまだ学習していないので、今は COCO のクラス（5 bus、39 bottle など）を部品の代わりに使う。
検出した枠（BBox）は、ラベル読み取り（perception/paddle_ocr_reader.py）が切り抜きに使う。
"""

import numpy as np


class YoloPartDetector:
    def __init__(self, weights: str, classes: list[int] | None = None, min_confidence: float = 0.5):
        from ultralytics import YOLO  # 重いので、使うときだけ import する

        self._model = YOLO(weights)  # 無ければ自動でダウンロードされる
        self.classes = classes  # この class_id だけを探す（None = すべて）
        self.min_confidence = min_confidence
        self._last_image = None
        self._last_box = None

    def detect(self, image: np.ndarray) -> str | None:
        """いちばん自信のある部品の class_id を文字列で返す（例: "5"）。見つからなければ None"""
        boxes = self._model.predict(
            image, conf=self.min_confidence, classes=self.classes, verbose=False
        )[0].boxes
        found = best_detection(boxes.cls.tolist(), boxes.conf.tolist(), boxes.xyxy.tolist())
        self._last_image = image
        self._last_box = found[1] if found else None
        return found[0] if found else None

    def box_for(self, image: np.ndarray) -> list[int] | None:
        """image の中の部品の枠 [x1, y1, x2, y2]。見つからなければ None

        pipeline は同じ画像で detect() → read() の順に呼ぶので、直前の detect() の結果を使う。
        違う画像なら検出し直す。
        """
        if image is not self._last_image:
            self.detect(image)
        return self._last_box


def best_detection(
    class_ids: list[float], confidences: list[float], boxes: list[list[float]]
) -> tuple[str, list[int]] | None:
    """いちばん自信のある検出の (class_id の文字列, 枠 [x1, y1, x2, y2]) を返す。何もなければ None"""
    if not class_ids:
        return None
    best = max(range(len(class_ids)), key=lambda i: confidences[i])
    return str(int(class_ids[best])), [round(v) for v in boxes[best]]


def class_ids_from_label_map(label_map: dict[str, str]) -> list[int]:
    """紐づけ定義にある class_id の一覧。YOLO はこれだけを部品として探す（人など関係ない物は無視する）"""
    try:
        return sorted(int(part) for part in label_map)
    except ValueError:
        raise ValueError(
            "YOLO を使うときは、紐づけ定義のキーを class_id（整数）にしてください"
        ) from None

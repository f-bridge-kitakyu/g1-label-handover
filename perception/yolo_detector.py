"""部品認識（YOLO）: 学習済みモデルで部品を検出し、class_id を返す

画像で試す設定（configs/images.yaml）では、COCO のクラス（5 bus、39 bottle など）を部品の代わりに使う。
実機の設定（configs/g1.yaml）では、チームで学習した perception/models/parts_yolo11n.pt
（0 green、1 black、2 white）を使う。
検出した枠（BBox）は、ラベル読み取り（paddle_ocr_reader.py / digit_label_reader.py）が切り抜きに使う。

backend:
    ultralytics … ultralytics で動かす（vision の環境。pixi run -e vision …）
    numpy       … ultralytics を使わず NumPy だけで動かす（既定の環境のまま動く。perception/yolo_numpy.py）
roi: 検査位置（画像の幅・高さに対する割合 [左, 上, 右, 下]）。枠の中心がこの中にある検出だけを使う
"""

import numpy as np


class YoloPartDetector:
    def __init__(
        self,
        weights: str,
        classes: list[int] | None = None,
        min_confidence: float = 0.5,
        backend: str = "ultralytics",
        roi: list[float] | None = None,
    ):
        if backend == "numpy":
            from perception.yolo_numpy import NumpyYoloModel

            self._model = NumpyYoloModel(weights)  # 重みのファイルが要る（ダウンロードしない）
        elif backend == "ultralytics":
            from ultralytics import YOLO  # 重いので、使うときだけ import する

            self._model = YOLO(weights)  # 無ければ自動でダウンロードされる
        else:
            raise ValueError(f"yolo.backend は ultralytics か numpy です（今: {backend}）")
        self.classes = classes  # この class_id だけを探す（None = すべて）
        self.min_confidence = min_confidence
        self.roi = roi
        self._last_image = None
        self._last_box = None

    def detect(self, image: np.ndarray) -> str | None:
        """いちばん自信のある部品の class_id を文字列で返す（例: "5"）。見つからなければ None"""
        boxes = self._model.predict(
            image, conf=self.min_confidence, classes=self.classes, verbose=False
        )[0].boxes
        cls, conf, xyxy = boxes.cls.tolist(), boxes.conf.tolist(), boxes.xyxy.tolist()
        roi = getattr(self, "roi", None)
        if roi:  # 検査位置の中の検出だけにする（押し出したあとの部品を見ないため）
            keep = [i for i, b in enumerate(xyxy) if in_roi(b, image.shape, roi)]
            cls, conf, xyxy = ([v[i] for i in keep] for v in (cls, conf, xyxy))
        found = best_detection(cls, conf, xyxy)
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


def in_roi(box, shape, roi) -> bool:
    """枠 [x1, y1, x2, y2] の中心が、roi（画像に対する割合 [左, 上, 右, 下]）の中にあるか"""
    height, width = shape[:2]
    cx, cy = (box[0] + box[2]) / 2 / width, (box[1] + box[3]) / 2 / height
    return roi[0] <= cx <= roi[2] and roi[1] <= cy <= roi[3]


def class_ids_from_label_map(label_map: dict[str, str]) -> list[int]:
    """紐づけ定義にある class_id の一覧。YOLO はこれだけを部品として探す（人など関係ない物は無視する）"""
    try:
        return sorted(int(part) for part in label_map)
    except ValueError:
        raise ValueError(
            "YOLO を使うときは、紐づけ定義のキーを class_id（整数）にしてください"
        ) from None

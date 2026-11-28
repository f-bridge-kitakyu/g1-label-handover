"""ラベル読み取り（PaddleOCR）: YOLO が見つけた部品の枠で画像を切り抜き、ラベルの数字を読む

部品が見つからない（枠がない）ときは、読めない扱い（None = 不一致で左へ）にする。
"""

import os
import re

import numpy as np

DIGITS = re.compile(r"[0-9]+")


class PaddleOcrLabelReader:
    def __init__(
        self,
        detector,
        model_dir: str,
        det_model: str = "PP-OCRv6_small_det",
        rec_model: str = "PP-OCRv6_small_rec",
        min_confidence: float = 0.5,
        margin: int = 10,
    ):
        # モデルの置き場所は import より前に環境変数で決める。
        # Windows では日本語を含むパス（ユーザーフォルダなど）からモデルを読めないので、リポジトリの中に置く
        os.environ.setdefault("PADDLE_PDX_CACHE_HOME", model_dir)
        os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")  # 起動時の接続確認を省く
        from paddleocr import PaddleOCR  # 重いので、使うときだけ import する

        self.detector = detector  # 部品の枠をもらう（YoloPartDetector.box_for）
        self.min_confidence = min_confidence
        self.margin = margin
        self._ocr = PaddleOCR(  # 無ければ自動でダウンロードされる
            text_detection_model_name=det_model,
            text_recognition_model_name=rec_model,
            use_doc_orientation_classify=False,
            use_doc_unwarping=False,
            use_textline_orientation=False,
            enable_mkldnn=False,  # PaddlePaddle 3.3 の CPU 版は oneDNN を使うと推論でエラーになる
        )

    def read(self, image: np.ndarray) -> str | None:
        """部品の上のラベルの数字を文字列で返す（例: "12"）。読めなければ None"""
        box = self.detector.box_for(image)
        if box is None:
            return None
        result = self._ocr.predict(crop_box(image, box, self.margin))[0]
        return pick_label_number(
            result["rec_texts"], result["rec_scores"], result["rec_boxes"], self.min_confidence
        )


def crop_box(image: np.ndarray, box: list[int], margin: int = 0) -> np.ndarray:
    """枠 [x1, y1, x2, y2] を、外側に margin px 広げて切り抜く（画像からははみ出さない）"""
    height, width = image.shape[:2]
    x1, y1, x2, y2 = box
    return image[
        max(0, y1 - margin) : min(height, y2 + margin),
        max(0, x1 - margin) : min(width, x2 + margin),
    ]


def pick_label_number(texts, scores, boxes, min_confidence: float) -> str | None:
    """数字だけの文字のうち、いちばん大きく写っているもの（= ラベル）を返す。なければ None

    部品の上には型番などの小さな数字もあり、自信度はどれも 1.0 近くになりやすいので、文字の大きさで選ぶ。
    texts / scores / boxes は PaddleOCR の rec_texts / rec_scores / rec_boxes（[x1, y1, x2, y2]）。
    """
    best, best_area = None, 0
    for text, score, (x1, y1, x2, y2) in zip(texts, scores, boxes):
        text = text.strip()
        area = (x2 - x1) * (y2 - y1)
        if DIGITS.fullmatch(text) and score >= min_confidence and area > best_area:
            best, best_area = text, area
    return best

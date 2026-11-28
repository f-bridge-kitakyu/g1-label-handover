"""全体の流れ: 撮影 → 部品認識 → ラベル読み取り → 照合 → 動作再生

部品（カメラ・認識・動作）は main で作って渡す。ここでは import しない。
"""

import logging

from verification.verify import verify

logger = logging.getLogger(__name__)

# 照合結果ごとに再生する動作
MATCH_CLIP = "hand_over_right"  # 一致 → 右の人へ押し出す
MISMATCH_CLIP = "return_left"  # 不一致 → 左へ押し戻す


class Pipeline:
    def __init__(self, camera, detector, reader, motion, label_map: dict[str, str]):
        self.camera = camera
        self.detector = detector
        self.reader = reader
        self.motion = motion
        self.label_map = label_map

    def run_once(self) -> dict:
        """部品 1 個ぶんを処理し、結果を返す

        カメラや動作が失敗したときは例外をそのまま上げる（動作はしない / 止める）。
        """
        image = self.camera.capture()
        part = self._safe_call("部品認識", self.detector.detect, image)
        label = self._safe_call("ラベル読み取り", self.reader.read, image)
        ok = verify(part, label, self.label_map)
        clip = MATCH_CLIP if ok else MISMATCH_CLIP
        self.motion.play(clip)
        return {
            "part": part,
            "label": label,
            "expected": self.label_map.get(part) if part else None,
            "ok": ok,
            "clip": clip,
        }

    @staticmethod
    def _safe_call(name: str, func, image):
        """認識が例外を出しても止めず、None（= 不一致で左へ）として扱う"""
        try:
            return func(image)
        except Exception:
            logger.exception("%s でエラー。不一致として扱います", name)
            return None

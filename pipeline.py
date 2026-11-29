"""全体の流れ: 撮影 → 部品認識 → ラベル読み取り → 照合 → 動作再生

部品（カメラ・認識・動作）は main で作って渡す。ここでは import しない。
"""

import logging
import time
from collections import Counter

from verification.verify import verify

logger = logging.getLogger(__name__)

# 照合結果ごとに再生する動作
MATCH_CLIP = "hand_over_right"  # 一致 → 右の人へ押し出す
MISMATCH_CLIP = "return_left"  # 不一致 → 左へ押し戻す


class Pipeline:
    def __init__(
        self, camera, detector, reader, motion, label_map: dict[str, str], vote_s: float = 0.0
    ):
        """vote_s: この秒数のあいだ撮り続けて判定し、いちばん多い判定に決める（0 なら 1 枚で決める）"""
        self.camera = camera
        self.detector = detector
        self.reader = reader
        self.motion = motion
        self.label_map = label_map
        self.vote_s = float(vote_s)

    def run_once(self) -> dict:
        """部品 1 個ぶんを処理し、結果を返す

        カメラや動作が失敗したときは例外をそのまま上げる（動作はしない / 止める）。
        """
        result = self.judge_once()
        self.act(result)
        return public(result)

    def judge_once(self) -> dict:
        """撮って判定するだけ（腕は動かさない）。"_image" と "_box" に、判定に使った画像と部品の枠が入る

        vote_s > 0 のときは、その秒数のあいだ撮り続け、いちばん多い（部品, ラベル）に決める。
        いちばん多い判定が半分に届かないとき（迷ったとき）は、ラベルを読めなかったことにする（左へ押し戻す）。
        """
        votes: Counter = Counter()
        frames: dict = {}
        end = time.monotonic() + self.vote_s
        while True:
            image = self.camera.capture()
            part = self._safe_call("部品認識", self.detector.detect, image)
            label = self._safe_call("ラベル読み取り", self.reader.read, image)
            box = None
            if part is not None and hasattr(self.detector, "box_for"):
                box = self._safe_call("部品の枠", self.detector.box_for, image)
            votes[(part, label)] += 1
            frames[(part, label)] = (image, box)
            if time.monotonic() >= end:
                break
        (part, label), top = votes.most_common(1)[0]
        image, box = frames[(part, label)]
        total = sum(votes.values())
        if total > 1 and top * 2 < total:
            label = None  # 迷った: 読めなかったことにして、梱包へは流さない
        ok = verify(part, label, self.label_map)
        result = {
            "part": part,
            "label": label,
            "expected": self.label_map.get(part) if part else None,
            "ok": ok,
            "clip": MATCH_CLIP if ok else MISMATCH_CLIP,
            "_image": image,
            "_box": box,
        }
        if total > 1:  # 多数決のときは、票の内わけも残す（例: {"0/1": 24, "0/-": 3}）
            result["votes"] = {
                f"{p if p is not None else '-'}/{lb if lb is not None else '-'}": c
                for (p, lb), c in votes.most_common()
            }
        return result

    def act(self, result: dict) -> None:
        """判定の結果どおりに腕を動かす（一致 → 右へ押し出す、それ以外 → 左へ押し戻す）"""
        self.motion.play(result["clip"])

    @staticmethod
    def _safe_call(name: str, func, image):
        """認識が例外を出しても止めず、None（= 不一致で左へ）として扱う"""
        try:
            return func(image)
        except Exception:
            logger.exception("%s でエラー。不一致として扱います", name)
            return None


def public(result: dict) -> dict:
    """ログと画面に出す項目だけ（画像などの "_" で始まる項目を除く）"""
    return {k: v for k, v in result.items() if not k.startswith("_")}

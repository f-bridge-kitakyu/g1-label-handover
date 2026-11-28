"""認識のモック: 決められた結果を順番に返す（最後まで行ったら先頭に戻る）"""

from itertools import cycle

import numpy as np


class MockPartDetector:
    def __init__(self, results: list[str | None]):
        # 例: ["part_A", "part_B", None]（None = 部品が見つからない）
        self._results = cycle(results)

    def detect(self, image: np.ndarray) -> str | None:
        return next(self._results)


class MockLabelReader:
    def __init__(self, results: list[str | None]):
        # 例: ["LBL-A", "LBL-X", None]（None = ラベルが読めない）
        self._results = cycle(results)

    def read(self, image: np.ndarray) -> str | None:
        return next(self._results)

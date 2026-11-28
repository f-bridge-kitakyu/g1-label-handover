"""カメラのモック: 本物の頭部カメラの代わりに、黒い画像を返す"""

import numpy as np


class MockCamera:
    def __init__(self, width: int = 640, height: int = 480):
        self._shape = (height, width, 3)

    def capture(self) -> np.ndarray:
        """撮影したふりをして、黒い画像（BGR）を返す"""
        return np.zeros(self._shape, dtype=np.uint8)

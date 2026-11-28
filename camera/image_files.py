"""画像ファイルのカメラ: 本物の頭部カメラの代わりに、保存した画像を名前順に 1 枚ずつ返す

最後まで行ったら先頭に戻る。
"""

import logging
from itertools import cycle
from pathlib import Path

import cv2
import numpy as np

logger = logging.getLogger(__name__)

SUFFIXES = {".jpg", ".jpeg", ".png", ".bmp"}


class ImageFileCamera:
    def __init__(self, image_dir: str | Path):
        self.paths = sorted(p for p in Path(image_dir).iterdir() if p.suffix.lower() in SUFFIXES)
        if not self.paths:
            raise ValueError(f"画像がありません: {image_dir}")
        self._paths = cycle(self.paths)

    def capture(self) -> np.ndarray:
        """次の画像を BGR で返す。読めないときは例外（pipeline は止まる）"""
        path = next(self._paths)
        logger.info("[images] %s", path.name)
        image = load_image(path)
        if image is None:
            raise OSError(f"画像を読めません: {path}")
        return image


def load_image(path: Path) -> np.ndarray | None:
    """画像を BGR で読む。読めなければ None

    cv2.imread は Windows で日本語を含むパスを読めないので、バイト列から読む。
    """
    data = np.fromfile(path, dtype=np.uint8)
    if data.size == 0:
        return None
    return cv2.imdecode(data, cv2.IMREAD_COLOR)

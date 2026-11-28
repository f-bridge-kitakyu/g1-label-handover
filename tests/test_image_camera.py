"""画像ファイルのカメラのテスト"""

import cv2
import numpy as np
import pytest

from camera.image_files import ImageFileCamera


def write_image(path, value):
    ok, data = cv2.imencode(path.suffix, np.full((4, 6, 3), value, dtype=np.uint8))
    assert ok
    data.tofile(path)


def test_returns_images_in_name_order_and_wraps(tmp_path):
    write_image(tmp_path / "b.png", 200)
    write_image(tmp_path / "a.png", 100)
    (tmp_path / "notes.txt").write_text("not an image", encoding="utf-8")

    camera = ImageFileCamera(tmp_path)
    assert [p.name for p in camera.paths] == ["a.png", "b.png"]
    values = [int(camera.capture()[0, 0, 0]) for _ in range(3)]
    assert values == [100, 200, 100]  # 最後まで行ったら先頭に戻る
    assert camera.capture().shape == (4, 6, 3)


def test_empty_folder_is_rejected(tmp_path):
    with pytest.raises(ValueError):
        ImageFileCamera(tmp_path)


def test_broken_image_raises(tmp_path):
    (tmp_path / "broken.jpg").write_bytes(b"not an image")
    camera = ImageFileCamera(tmp_path)
    with pytest.raises(OSError):
        camera.capture()

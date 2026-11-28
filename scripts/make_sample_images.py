"""画像で試すためのサンプル画像を作る（data/samples/ に保存。git には入れない）

ultralytics に入っている写真に、数字のラベルを描く。configs/label_map_coco.yaml（5 bus → "12"）での判定:
    ok_12.jpg       バスに 12 のラベル               → 一致（右へ）
    ng_34.jpg       バスに 34 のラベル               → ラベル違い（左へ）
    ng_nolabel.jpg  バスにラベルなし                 → ラベル違い・読めない（左へ）
    ng_nopart.jpg   バスもボトルも写っていない写真   → 部品が見つからない（左へ）

使い方:
    python scripts/make_sample_images.py [--out data/samples]
"""

import argparse
from pathlib import Path

import cv2
import numpy as np
from ultralytics.utils import ASSETS


def draw_label(image: np.ndarray, text: str, x: int = 300, y: int = 260) -> np.ndarray:
    """白いラベルに黒い数字を描く。位置の初期値はバス（bus.jpg）の車体の上"""
    out = image.copy()
    w, h = 240, 140
    cv2.rectangle(out, (x, y), (x + w, y + h), (255, 255, 255), -1)
    cv2.rectangle(out, (x, y), (x + w, y + h), (0, 0, 0), 3)
    cv2.putText(out, text, (x + 30, y + 105), cv2.FONT_HERSHEY_SIMPLEX, 3.2, (0, 0, 0), 9)
    return out


def save(path: Path, image: np.ndarray) -> None:
    ok, data = cv2.imencode(path.suffix, image)
    if not ok:
        raise RuntimeError(f"画像を保存できません: {path}")
    data.tofile(path)  # cv2.imwrite は Windows で日本語を含むパスに書けない
    print(f"保存: {path}")


def main() -> None:
    parser = argparse.ArgumentParser(description="画像で試すためのサンプル画像を作る")
    parser.add_argument("--out", type=Path, default=Path("data/samples"))
    args = parser.parse_args()

    bus = cv2.imread(str(ASSETS / "bus.jpg"))
    people = cv2.imread(str(ASSETS / "zidane.jpg"))
    if bus is None or people is None:
        raise RuntimeError(f"ultralytics のサンプル写真を読めません: {ASSETS}")

    args.out.mkdir(parents=True, exist_ok=True)
    save(args.out / "ok_12.jpg", draw_label(bus, "12"))
    save(args.out / "ng_34.jpg", draw_label(bus, "34"))
    save(args.out / "ng_nolabel.jpg", bus)
    save(args.out / "ng_nopart.jpg", draw_label(people, "12", x=40, y=40))


if __name__ == "__main__":
    main()

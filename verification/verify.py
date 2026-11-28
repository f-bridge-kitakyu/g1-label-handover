"""照合: 部品とラベルが紐づけ定義と合っているかを判定する"""

from pathlib import Path

import yaml


def load_label_map(path: str | Path) -> dict[str, str]:
    """紐づけ定義（部品名 → 正しいラベルの文字）を YAML から読み込む"""
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    return {str(part): str(label) for part, label in data.items()}


def verify(part: str | None, label: str | None, label_map: dict[str, str]) -> bool:
    """部品名が紐づけ定義にあり、ラベルの文字が正解と一致すれば True

    部品が見つからない・ラベルが読めない（None）ときは False（左へ押し戻す）。
    """
    if part is None or label is None:
        return False
    expected = label_map.get(part)
    return expected is not None and label.strip() == expected

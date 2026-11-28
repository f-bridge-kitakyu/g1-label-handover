"""照合のテスト"""

from pathlib import Path

import pytest

from verification.verify import load_label_map, verify

LABEL_MAP = {"part_A": "LBL-A", "part_B": "LBL-B"}


@pytest.mark.parametrize(
    ("part", "label", "expected"),
    [
        ("part_A", "LBL-A", True),  # 一致
        ("part_A", " LBL-A \n", True),  # 前後の空白は無視する
        ("part_A", "LBL-B", False),  # ラベル違い
        ("part_X", "LBL-A", False),  # 紐づけ定義にない部品
        (None, "LBL-A", False),  # 部品が見つからない
        ("part_A", None, False),  # ラベルが読めない
    ],
)
def test_verify(part, label, expected):
    assert verify(part, label, LABEL_MAP) is expected


def test_load_label_map_reads_repo_config():
    label_map = load_label_map(
        Path(__file__).parent.parent / "configs" / "label_map.yaml"
    )
    assert label_map["part_A"] == "LBL-A"
    assert all(isinstance(v, str) for v in label_map.values())

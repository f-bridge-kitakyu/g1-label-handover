"""CLI: 設定を読み、部品を作って pipeline に渡し、部品 1 個ずつ処理する

使い方:
    python main.py            # Enter で 1 個処理 / q で終了
    python main.py --auto     # モックのシナリオを 1 周して終了
    python main.py --real     # 実機（実機用の動作が入るまでは使えない）
"""

import argparse
import json
import logging
import sys
from datetime import datetime
from pathlib import Path

import yaml

from pipeline import Pipeline
from verification.verify import load_label_map

ROOT = Path(__file__).resolve().parent
logger = logging.getLogger(__name__)


# ---- 部品の組み立て（本物の実装は、選ばれたときだけ import する） ----


def build_camera(cfg: dict):
    if cfg["camera"] == "mock":
        from camera.mock import MockCamera

        return MockCamera()
    raise ValueError(f"未対応のカメラ: {cfg['camera']}")


def build_detector(cfg: dict):
    if cfg["part_detector"] == "mock":
        from perception.mock import MockPartDetector

        return MockPartDetector([s["part"] for s in cfg["mock"]["scenario"]])
    raise ValueError(f"未対応の部品認識: {cfg['part_detector']}")


def build_reader(cfg: dict):
    if cfg["label_reader"] == "mock":
        from perception.mock import MockLabelReader

        return MockLabelReader([s["label"] for s in cfg["mock"]["scenario"]])
    raise ValueError(f"未対応のラベル読み取り: {cfg['label_reader']}")


def build_motion(cfg: dict):
    if cfg["motion"] == "mock":
        from motion.mock import MockMotionPlayer

        return MockMotionPlayer()
    raise ValueError(f"未対応の動作: {cfg['motion']}")


# ---- 実行 ----


def resolve(path: str) -> Path:
    """相対パスはリポジトリ直下から解決する"""
    p = Path(path)
    return p if p.is_absolute() else ROOT / p


def format_result(n: int, result: dict) -> str:
    """画面に出す 1 行。例: #2 NG part=part_A label=LBL-X expected=LBL-A → return_left"""
    status = "OK" if result["ok"] else "NG"
    return (
        f"#{n} {status} part={result['part']} label={result['label']} "
        f"expected={result['expected']} → {result['clip']}"
    )


def confirm_real() -> bool:
    answer = input(
        "実機で動かします。両隣の作業者に声をかけ、非常停止を手元に用意しましたか？ [y/N] "
    )
    return answer.strip().lower() == "y"


def parse_args(argv):
    parser = argparse.ArgumentParser(
        description="G1 ラベル照合: 一致なら右へ、不一致なら左へ"
    )
    parser.add_argument("--config", default="configs/default.yaml", help="設定ファイル")
    parser.add_argument(
        "--auto",
        action="store_true",
        help="Enter を待たずにモックのシナリオを 1 周して終了",
    )
    parser.add_argument("--real", action="store_true", help="実機で動かす")
    parser.add_argument("--log-dir", help="ログの出力先（設定ファイルより優先）")
    return parser, parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    # 結果の行（print）と順番がずれないよう、ログも stdout に出す
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)
    parser, args = parse_args(argv)

    with open(resolve(args.config), encoding="utf-8") as f:
        cfg = yaml.safe_load(f)

    # 安全: 実機の動作は --real のときだけ。--real にはモック以外の動作が必要
    if args.real and cfg["motion"] == "mock":
        parser.error(
            "--real には実機用の動作（motion）の設定が必要です。まだ用意されていません"
        )
    if not args.real and cfg["motion"] != "mock":
        parser.error("実機用の動作は --real を付けたときだけ使えます")
    if args.real and not confirm_real():
        print("中止しました")
        return 1

    pipeline = Pipeline(
        camera=build_camera(cfg),
        detector=build_detector(cfg),
        reader=build_reader(cfg),
        motion=build_motion(cfg),
        label_map=load_label_map(resolve(cfg["label_map"])),
    )

    log_dir = Path(args.log_dir) if args.log_dir else resolve(cfg["log_dir"])
    log_dir.mkdir(parents=True, exist_ok=True)
    # 同じ秒に複数回起動してもぶつからないよう、マイクロ秒まで入れる
    log_path = log_dir / f"{datetime.now():%Y%m%d-%H%M%S-%f}.jsonl"

    if args.auto:
        total = len(cfg["mock"]["scenario"])
    else:
        total = None
        print("Enter で 1 個処理 / q で終了")

    n = 0
    with open(log_path, "a", encoding="utf-8") as log_file:
        while total is None or n < total:
            if total is None:
                try:
                    if input("> ").strip().lower() == "q":
                        break
                except (EOFError, KeyboardInterrupt):
                    break
            n += 1
            try:
                result = pipeline.run_once()
            except Exception:
                # カメラや動作の失敗。ロボットの状態が分からないので止める
                logger.exception("#%d でエラー。停止します", n)
                return 1
            print(format_result(n, result))
            record = {
                "n": n,
                "time": datetime.now().isoformat(timespec="seconds"),
                **result,
            }
            log_file.write(json.dumps(record, ensure_ascii=False) + "\n")
            log_file.flush()

    print(f"ログ: {log_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""CLI: 設定を読み、部品を作って pipeline に渡し、部品 1 個ずつ処理する

使い方:
    python main.py            # Enter で 1 個処理 / q で終了
    python main.py --auto     # モックのシナリオを 1 周して終了
    python main.py --config configs/images.yaml --auto   # 保存した画像を YOLO + PaddleOCR で判定
    python main.py --config configs/g1.yaml --real   # 実機の G1（頭部カメラ・画像認識・記録した腕の動き）
"""

import argparse
import json
import logging
import sys
from datetime import datetime
from pathlib import Path

import yaml

from pipeline import MATCH_CLIP, Pipeline, public
from verification.verify import load_label_map

ROOT = Path(__file__).resolve().parent
logger = logging.getLogger(__name__)


# ---- 部品の組み立て（本物の実装は、選ばれたときだけ import する） ----


def build_camera(cfg: dict):
    if cfg["camera"] == "mock":
        from camera.mock import MockCamera

        return MockCamera()
    if cfg["camera"] == "images":
        from camera.image_files import ImageFileCamera

        return ImageFileCamera(resolve(cfg["images"]["dir"]))
    if cfg["camera"] == "unitree_live":
        from camera.unitree_live import UnitreeLiveCamera

        return UnitreeLiveCamera(**cfg.get("unitree_live", {}))
    raise ValueError(f"未対応のカメラ: {cfg['camera']}")


def build_detector(cfg: dict, label_map: dict[str, str]):
    if cfg["part_detector"] == "mock":
        from perception.mock import MockPartDetector

        return MockPartDetector([s["part"] for s in cfg["mock"]["scenario"]])
    if cfg["part_detector"] == "yolo":
        from perception.yolo_detector import YoloPartDetector, class_ids_from_label_map

        use_os_trust_store()
        return YoloPartDetector(
            str(resolve(cfg["yolo"]["weights"])),
            classes=class_ids_from_label_map(label_map),
            min_confidence=cfg["yolo"]["min_confidence"],
            backend=cfg["yolo"].get("backend", "ultralytics"),
            roi=cfg.get("inspection_roi"),
        )
    raise ValueError(f"未対応の部品認識: {cfg['part_detector']}")


def build_reader(cfg: dict, detector):
    if cfg["label_reader"] == "mock":
        from perception.mock import MockLabelReader

        return MockLabelReader([s["label"] for s in cfg["mock"]["scenario"]])
    if cfg["label_reader"] == "paddleocr":
        from perception.paddle_ocr_reader import PaddleOcrLabelReader

        use_os_trust_store()
        ocr = cfg["paddleocr"]
        return PaddleOcrLabelReader(
            detector,  # 部品の枠で切り抜いてから読む
            str(resolve(ocr["model_dir"])),
            det_model=ocr["det_model"],
            rec_model=ocr["rec_model"],
            min_confidence=ocr["min_confidence"],
            margin=ocr["margin"],
        )
    if cfg["label_reader"] == "digit":
        from perception.digit_label_reader import DigitLabelReader

        # 部品の枠の中の付箋を読む（部品認識がモックなら、検査位置の中を探す）
        return DigitLabelReader(
            detector=detector if hasattr(detector, "box_for") else None,
            roi=cfg.get("inspection_roi"),
            **cfg.get("digit_label", {}),
        )
    raise ValueError(f"未対応のラベル読み取り: {cfg['label_reader']}")


def build_motion(cfg: dict):
    if cfg["motion"] == "mock":
        from motion.mock import MockMotionPlayer

        return MockMotionPlayer()
    if cfg["motion"] == "arm_clip":
        from motion.arm_clip_player import ArmClipPlayer

        return ArmClipPlayer(**cfg["arm_clip"])
    if cfg["motion"] == "sim_motion":
        from motion.sim_motion_player import SimMotionPlayer

        return SimMotionPlayer(**cfg["sim_motion"])
    raise ValueError(f"未対応の動作: {cfg['motion']}")


# ---- 1 件目は合格として右へ（--first-pass） ----

FIRST_PASS = "1件目は合格扱い"


def force_pass(r: dict) -> dict:
    """判定にかかわらず合格（右へ押し出す）にする。もとの判定は "judged" に残す"""
    judged = {k: r[k] for k in ("part", "label", "expected", "ok")}
    return {**r, "ok": True, "clip": MATCH_CLIP, "forced": FIRST_PASS, "judged": judged}


# ---- 判定を声で知らせてから動かす（設定の announce: true。本番のデモ） ----


def announce_text(result: dict) -> str:
    """判定のあと、腕を動かす前に話す言葉（Mac の声）"""
    if result["ok"]:
        return "確認OK。梱包へ送ります。"
    if result["part"] is None:
        return "部品が見えません。貼り直しに戻します。"
    if result["label"] is None:
        return "ラベルを読めません。貼り直しに戻します。"
    return "ラベルが違います。貼り直しに戻します。"


class Announcer:
    """判定 → 声で知らせる → 腕を動かす（確かめずに続けて動かす）"""

    def __init__(self):
        from camera.live_judge import Speaker

        self.speaker = Speaker()

    def run(self, pipeline: Pipeline, force: bool = False) -> dict:
        r = pipeline.judge_once()
        if force:
            r = force_pass(r)
        self.speaker.say(announce_text(r))
        pipeline.act(r)
        return public(r)


# ---- 1 個ずつ確かめながら動かす（--step） ----


class Stepper:
    """判定 → 声と画面で知らせる → 人が確かめる → 腕を動かす、を 1 個ずつ行う"""

    def __init__(self, cfg: dict, log_path: Path):
        from camera.live_judge import DEFAULT_PART_NAMES, Speaker

        self.names = {**DEFAULT_PART_NAMES, **cfg.get("live_judge", {}).get("part_names", {})}
        self.speaker = Speaker()
        self.snap_dir = log_path.with_name(log_path.stem + "_images")  # ログの隣に、判定に使った画像

    def run(self, pipeline: Pipeline, n: int, force: bool = False) -> dict:
        from camera.live_judge import phrase

        r = pipeline.judge_once()
        if force:
            r = force_pass(r)
            print(f"  （{FIRST_PASS}。判定は part={r['judged']['part']} label={r['judged']['label']}）")
        where = "右へ押し出します" if r["clip"] == MATCH_CLIP else "左へ押し戻します"
        said = f"{phrase(r['part'], r['label'], r['ok'], self.names) or '何も見えません'}。{where}"
        print(f"{format_result(n, public(r))}（まだ動かしていません）")
        print(f"  {said}")
        image_path = self.save(r, n)
        if image_path:
            print(f"  判定に使った画像: {image_path}")
        self.speaker.say(said)
        answer = input("  動かすなら Enter、動かさないなら n: ").strip().lower()
        moved = answer != "n"
        if moved:
            pipeline.act(r)
        else:
            print("  動かしませんでした")
        return {**public(r), "moved": moved}

    def save(self, r: dict, n: int) -> Path | None:
        """判定に使った 1 枚に、部品の枠と結果を描いて残す"""
        image = r.get("_image")
        if image is None:
            return None
        import cv2

        from camera.live_judge import draw

        self.snap_dir.mkdir(parents=True, exist_ok=True)
        path = self.snap_dir / f"{n:02d}_{r['clip']}.jpg"
        vis = draw(image, {**public(r), "box": r.get("_box")}, None, 0.0, 0.0)
        cv2.imwrite(str(path), vis)
        return path


# ---- 実行 ----


def resolve(path: str) -> Path:
    """相対パスはリポジトリ直下から解決する"""
    p = Path(path)
    return p if p.is_absolute() else ROOT / p


def use_os_trust_store() -> None:
    """モデルのダウンロード用。truststore が入っていれば、HTTPS を OS の証明書ストアで検証する

    社内ネットワークで通信が検査されていても、証明書エラーにならないようにする。
    """
    try:
        import truststore
    except ImportError:
        return
    truststore.inject_into_ssl()


def auto_total(cfg: dict, camera) -> int:
    """--auto で処理する個数: 画像のカメラなら全画像、それ以外はモックのシナリオを 1 周"""
    if cfg["camera"] == "images":
        return len(camera.paths)
    return len(cfg["mock"]["scenario"])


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
        help="Enter を待たずにモックのシナリオ（画像のカメラなら全画像）を 1 周して終了",
    )
    parser.add_argument("--real", action="store_true", help="実機で動かす")
    parser.add_argument(
        "--first-pass",
        action="store_true",
        help="1 件目だけは判定にかかわらず合格として右へ押し出す（判定はログに残す）",
    )
    parser.add_argument(
        "--step",
        action="store_true",
        help="1 個ずつ、判定を声と画面で知らせ、Enter で確かめてから腕を動かす（n で動かさない）",
    )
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
            "--real には実機用の動作（motion）の設定が必要です（例: --config configs/g1.yaml）"
        )
    if not args.real and cfg["motion"] != "mock":
        parser.error("実機用の動作は --real を付けたときだけ使えます")
    if args.step and args.auto:
        parser.error("--step は --auto と一緒に使えません（1 個ずつ確かめるため）")
    if args.auto and cfg["camera"] != "images" and "mock" not in cfg:
        parser.error(
            "--auto は、モックのシナリオ（mock.scenario）か画像のカメラの設定だけで使えます"
        )

    # 設定の誤り（記録や重みが無いなど）は、実機の確認を聞く前に知らせる。ここでは何も動かさない
    try:
        label_map = load_label_map(resolve(cfg["label_map"]))
        camera = build_camera(cfg)
        detector = build_detector(cfg, label_map)
        pipeline = Pipeline(
            camera=camera,
            detector=detector,
            reader=build_reader(cfg, detector),
            motion=build_motion(cfg),
            label_map=label_map,
            vote_s=cfg.get("vote_seconds", 0.0),
        )
    except (ValueError, ImportError, OSError) as e:
        print(e)
        return 2

    if args.real and not confirm_real():
        print("中止しました")
        return 1

    log_dir = Path(args.log_dir) if args.log_dir else resolve(cfg["log_dir"])
    log_dir.mkdir(parents=True, exist_ok=True)
    # 同じ秒に複数回起動してもぶつからないよう、マイクロ秒まで入れる
    log_path = log_dir / f"{datetime.now():%Y%m%d-%H%M%S-%f}.jsonl"

    if args.auto:
        total = auto_total(cfg, camera)
    else:
        total = None
        print("Enter で 1 個処理 / q で終了")
    stepper = Stepper(cfg, log_path) if args.step else None
    announcer = Announcer() if cfg.get("announce") and stepper is None else None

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
            force = (args.first_pass or bool(cfg.get("first_pass"))) and n == 1
            try:
                if stepper is not None:
                    result = stepper.run(pipeline, n, force)
                elif announcer is not None:
                    result = announcer.run(pipeline, force)
                elif force:
                    r = force_pass(pipeline.judge_once())
                    pipeline.act(r)
                    result = public(r)
                else:
                    result = pipeline.run_once()
            except Exception:
                # カメラや動作の失敗。ロボットの状態が分からないので止める
                logger.exception("#%d でエラー。停止します", n)
                return 1
            print(format_result(n, result))
            if result.get("forced"):
                print(
                    f"  （{result['forced']}。判定は part={result['judged']['part']} "
                    f"label={result['judged']['label']} → {'一致' if result['judged']['ok'] else '不一致'}）"
                )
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

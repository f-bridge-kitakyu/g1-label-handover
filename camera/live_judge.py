"""頭部カメラのライブ映像で部品とラベルを判定し続け、判定がそろったら声で知らせる（G1 は動かない）

実機の通し（main.py --real）の前に、「いまの映像で正しく判定できているか」を確かめるための道具。
判定は configs/g1.yaml と同じ（検査位置・YOLO・ラベルの見本・紐づけ定義）。腕は動かさない。

使い方（Mac、このリポジトリのフォルダで。PC2 で cam_stream.py を動かしておく）:
    pixi run g1 live                # 画面に判定を重ね、そろったら「1、緑、一致」などと話す
    pixi run g1 live --no-voice     # 声を出さない（画面とターミナルだけ）
    pixi run g1 live --stable 5     # 何回続けて同じ判定になったら話すか（初期 3）
キー: q / Esc で終了、s で静止画を outputs/snapshots/ に保存

話す言葉:
    「1、緑、一致」          … ラベル 1 を読み、部品は緑。紐づけ定義と合う（実機なら右へ押し出す）
    「2、緑、不一致」        … ラベルと部品が合わない（実機なら左へ押し戻す）
    「緑、ラベルが読めません」 … 部品は見えたが、ラベルを読めない（実機なら左へ押し戻す）
    「1、部品が見えません」    … ラベルは読めたが、部品が見えない（実機なら左へ押し戻す）
何も見えない状態が続くと、次に置いた部品をまた話す。判定の記録は outputs/logs/live_judge_*.csv に残る。
"""

import argparse
import csv
import logging
import shutil
import subprocess
import sys
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path

import numpy as np

logger = logging.getLogger(__name__)

# 話すときの部品の名前（configs/g1.yaml の live_judge.part_names で変えられる）
DEFAULT_PART_NAMES = {"0": "緑", "1": "黒", "2": "白"}
NOTHING = (None, None)  # 部品もラベルも見えない


def phrase(part, label, ok: bool, names: dict) -> str | None:
    """判定を、話す言葉にする。何も見えなければ None"""
    if part is None and label is None:
        return None
    name = names.get(part, f"部品{part}") if part is not None else None
    if part is None:
        return f"{label}、部品が見えません"
    if label is None:
        return f"{name}、ラベルが読めません"
    return f"{label}、{name}、{'一致' if ok else '不一致'}"


class Announcer:
    """同じ判定が stable 回続いたら、1 回だけ話す。何も見えない状態が続いたら、また話せるようにする"""

    def __init__(self, stable: int = 3):
        self.stable = max(1, stable)
        self._recent: deque = deque(maxlen=self.stable)
        self.spoken = None  # 最後に話した判定（部品, ラベル）

    def update(self, key: tuple) -> bool:
        """key: (部品, ラベル)。話すときだけ True"""
        self._recent.append(key)
        if len(self._recent) < self.stable or len(set(self._recent)) != 1:
            return False
        if key == NOTHING:
            self.spoken = None
            return False
        if key == self.spoken:
            return False
        self.spoken = key
        return True


class Speaker:
    """Mac の say で話す（日本語の声）。前の言葉が終わっていなければ止めて、新しい方を話す"""

    def __init__(self, enabled: bool = True, voice: str = "Kyoko"):
        self.enabled = enabled and shutil.which("say") is not None
        self.voice = voice
        self._proc = None
        if enabled and not self.enabled:
            print("この PC には say が無いので、声は出しません（画面とターミナルだけ）")

    def say(self, text: str) -> None:
        if not self.enabled:
            return
        if self._proc is not None and self._proc.poll() is None:
            self._proc.terminate()
        self._proc = subprocess.Popen(["say", "-v", self.voice, text])


class LiveJudge:
    """1 枚ずつ判定し、話す・記録する（画面は持たない）"""

    def __init__(
        self,
        detector,
        reader,
        label_map: dict,
        speaker,
        names: dict | None = None,
        stable: int = 3,
        log_path: Path | None = None,
    ):
        from verification.verify import verify

        self._verify = verify
        self.detector, self.reader, self.label_map = detector, reader, label_map
        self.speaker = speaker
        self.names = {**DEFAULT_PART_NAMES, **(names or {})}
        self.announcer = Announcer(stable)
        self.n = 0
        self._log_file = self._log = None
        if log_path is not None:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            self._log_file = open(log_path, "a", newline="", encoding="utf-8")
            self._log = csv.writer(self._log_file)
            self._log.writerow(
                ["time", "n", "part", "label", "expected", "verdict", "said"]
            )

    def step(self, image: np.ndarray) -> dict:
        part = self.detector.detect(image)
        label = self.reader.read(image)
        box = (
            self.detector.box_for(image) if hasattr(self.detector, "box_for") else None
        )
        expected = self.label_map.get(part) if part is not None else None
        ok = self._verify(part, label, self.label_map)
        self.n += 1
        said = None
        if self.announcer.update((part, label)):
            said = phrase(part, label, ok, self.names)
            if said:
                print(
                    f"{datetime.now():%H:%M:%S} {said}（部品 {part}、ラベル {label}、正しいラベル {expected}）"
                )
                self.speaker.say(said)
        if self._log is not None and (part is not None or label is not None or said):
            self._log.writerow(
                [
                    datetime.now().isoformat(timespec="milliseconds"),
                    self.n,
                    part,
                    label,
                    expected,
                    "一致" if ok else "不一致",
                    said or "",
                ]
            )
            self._log_file.flush()
        return {
            "part": part,
            "label": label,
            "expected": expected,
            "ok": ok,
            "box": box,
            "said": said,
        }

    def close(self) -> None:
        if self._log_file is not None:
            self._log_file.close()


def draw(
    image: np.ndarray, result: dict | None, roi, fps: float, judge_fps: float
) -> np.ndarray:
    """判定を映像に重ねる（文字は英数字だけ。OpenCV は日本語を描けない）"""
    import cv2

    vis = image.copy()
    h, w = vis.shape[:2]
    if roi:
        x1, y1, x2, y2 = (
            int(roi[0] * w),
            int(roi[1] * h),
            int(roi[2] * w),
            int(roi[3] * h),
        )
        cv2.rectangle(vis, (x1, y1), (x2, y2), (0, 255, 255), 1)
    text = f"{w}x{h}  {fps:.1f} fps  judge {judge_fps:.1f}/s"
    cv2.putText(vis, text, (10, 25), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 0), 2)
    if result is not None:
        part, label = result["part"], result["label"]
        if part is None and label is None:
            line, color = "nothing", (200, 200, 200)
        elif part is None or label is None:
            line, color = f"part {part}  label {label}  -> NG (left)", (0, 200, 255)
        else:
            verdict = "OK (right)" if result["ok"] else "NG (left)"
            line = f"part {part}  label {label}  expected {result['expected']}  -> {verdict}"
            color = (0, 200, 0) if result["ok"] else (0, 0, 255)
        if result.get("box"):
            b = result["box"]
            cv2.rectangle(vis, (b[0], b[1]), (b[2], b[3]), color, 3)
        cv2.putText(vis, line, (10, 60), cv2.FONT_HERSHEY_SIMPLEX, 0.9, color, 2)
    return vis


def run(
    camera, judge: LiveJudge, roi=None, save_dir: Path = Path("outputs/snapshots")
) -> int:
    """映像を出しながら、裏で最新の 1 枚を判定し続ける"""
    import cv2

    from camera.unitree_live import save_snapshot

    title = "G1 live judge  (q: quit / s: save)"
    camera.timeout_s = min(camera.timeout_s, 1.0)
    latest = {"image": None, "result": None, "judged": 0}
    lock = threading.Lock()
    stop = threading.Event()

    def worker():
        done = None
        while not stop.is_set():
            with lock:
                image = latest["image"]
            if image is None or image is done:
                time.sleep(0.01)
                continue
            try:
                result = judge.step(image)
            except Exception:
                logger.exception("判定でエラーが出ました")
                time.sleep(0.5)
                continue
            done = image
            with lock:
                latest["result"] = result
                latest["judged"] += 1

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    print(
        "判定を始めます。部品を検査位置に置くと、判定がそろったときに話します（q / Esc で終了、s で保存）"
    )
    last, fps, judge_fps, n, j0, t0 = None, 0.0, 0.0, 0, 0, time.monotonic()
    try:
        while True:
            try:
                image = camera.capture()
                last = image
                n += 1
                with lock:
                    latest["image"] = image
            except RuntimeError as e:
                print(e)
                image = None
            now = time.monotonic()
            if now - t0 >= 1.0:
                with lock:
                    judged = latest["judged"]
                fps, judge_fps = n / (now - t0), (judged - j0) / (now - t0)
                n, j0, t0 = 0, judged, now
            if last is not None:
                with lock:
                    result = latest["result"]
                try:
                    cv2.imshow(title, draw(last, result, roi, fps, judge_fps))
                except cv2.error:
                    print("この OpenCV は画面を出せません")
                    return 1
            key = cv2.waitKey(1) & 0xFF
            if key in (ord("q"), 27):
                return 0
            if key == ord("s") and last is not None:
                print(f"保存しました: {save_snapshot(last, save_dir)}")
    finally:
        stop.set()
        thread.join(timeout=2)
        judge.close()
        cv2.destroyAllWindows()


def main(argv: list[str], cfg: dict) -> int:
    """pixi run g1 live から呼ぶ。cfg は configs/g1.yaml"""
    parser = argparse.ArgumentParser(
        prog="g1 live", description="ライブ映像で判定し、声で知らせる（G1 は動かない）"
    )
    parser.add_argument("--no-voice", action="store_true", help="声を出さない")
    opts = cfg.get("live_judge", {})
    parser.add_argument(
        "--stable",
        type=int,
        default=opts.get("stable", 3),
        help="何回続けて同じ判定になったら話すか",
    )
    parser.add_argument(
        "--url", help="PC2 の配信の場所（省略時は configs/g1.yaml の unitree_live.url）"
    )
    args = parser.parse_args(argv)

    import g1
    from camera.unitree_live import DEFAULT_URL, UnitreeLiveCamera
    from motion.arm_clip_player import ROOT

    try:
        detector, reader, label_map = g1.build_perception(cfg)
    except (ImportError, ValueError, OSError) as e:
        print(e)
        return 1
    url = args.url or cfg.get("unitree_live", {}).get("url", DEFAULT_URL)
    log_path = (
        ROOT / "outputs" / "logs" / f"live_judge_{datetime.now():%Y%m%d-%H%M%S}.csv"
    )
    judge = LiveJudge(
        detector,
        reader,
        label_map,
        Speaker(enabled=not args.no_voice),
        names=opts.get("part_names"),
        stable=args.stable,
        log_path=log_path,
    )
    print(f"判定の記録: {log_path.relative_to(ROOT)}")
    camera = UnitreeLiveCamera(url, timeout_s=10.0)
    try:
        return run(
            camera,
            judge,
            roi=cfg.get("inspection_roi"),
            save_dir=ROOT / "outputs" / "snapshots",
        )
    except KeyboardInterrupt:
        return 0
    finally:
        camera.close()


if __name__ == "__main__":
    from motion.arm_clip_player import load_settings

    sys.exit(main(sys.argv[1:], load_settings("configs/g1.yaml")))

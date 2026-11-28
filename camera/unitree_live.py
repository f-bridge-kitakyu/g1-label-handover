"""G1 の頭のカメラのライブ映像を受け取る（PC2 が配信する MJPEG）

G1 の中の PC（PC2）で camera/pc2/cam_stream.py を動かすと、頭のカメラの映像が
http://192.168.123.164:8080/stream に流れる。このクラスは裏でそれを受け取り続け、
capture() で「呼んだあとに届いた 1 枚」を返す。途切れたら、自動でつなぎ直す。

映像を見る（Mac。q / Esc で終了、s で静止画を outputs/snapshots/ に保存、
r で検査位置を囲むと configs/g1.yaml の inspection_roi に書く値を表示）:
    pixi run live
    pixi run python -m camera.unitree_live --url http://192.168.123.164:8080/stream
    pixi run python -m camera.unitree_live --check   # 1 枚だけ受け取り、大きさを表示して保存する
"""

import argparse
import logging
import sys
import threading
import time
import urllib.request
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

logger = logging.getLogger(__name__)

DEFAULT_URL = "http://192.168.123.164:8080/stream"
SOI = b"\xff\xd8"  # JPEG の始まり
EOI = b"\xff\xd9"  # JPEG の終わり


class MjpegParser:
    """MJPEG の流れ（バイト列）から、JPEG を 1 枚ずつ切り出す

    区切りの行（--frame、Content-Type など）は読み飛ばし、JPEG の始まりと終わりの印だけを見る。
    """

    def __init__(self, max_buffer: int = 8 * 1024 * 1024):
        self._buf = bytearray()
        self._max_buffer = max_buffer

    def feed(self, chunk: bytes) -> list[bytes]:
        self._buf += chunk
        frames = []
        while True:
            start = self._buf.find(SOI)
            if start < 0:
                # 最後の 1 バイトは、次の始まりの印の前半かもしれないので残す
                del self._buf[:-1]
                break
            end = self._buf.find(EOI, start + 2)
            if end < 0:
                del self._buf[:start]
                break
            frames.append(bytes(self._buf[start : end + 2]))
            del self._buf[: end + 2]
        # 終わりの印が来ないまま大きくなった（壊れた流れ）
        if len(self._buf) > self._max_buffer:
            self._buf.clear()
        return frames


class UnitreeLiveCamera:
    def __init__(
        self,
        url: str = DEFAULT_URL,
        timeout_s: float = 5.0,
        read_timeout_s: float = 3.0,
    ):
        """url: PC2 の配信の場所 / timeout_s: capture() が新しい 1 枚を待つ秒数
        read_timeout_s: この秒数データが来なければ、つなぎ直す
        """
        self.url = url
        self.timeout_s = timeout_s
        self.read_timeout_s = read_timeout_s
        # ロボットは同じ LAN にいるので、プロキシの設定があっても使わない
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self._cond = threading.Condition()
        self._frame = None
        self._count = 0
        self._connects = 0
        self._error = None
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._run, name="unitree-live", daemon=True
        )
        self._thread.start()

    # ---- 使う側 ----

    def capture(self) -> np.ndarray:
        """呼んだあとに届いた 1 枚（BGR）を返す。timeout_s 秒届かなければ RuntimeError"""
        deadline = time.monotonic() + self.timeout_s
        with self._cond:
            start = self._count
            while self._count == start:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    detail = f"（最後のエラー: {self._error}）" if self._error else ""
                    raise RuntimeError(
                        f"カメラの映像が {self.timeout_s:g} 秒届きません: {self.url}{detail}。"
                        "PC2 で cam_stream.py が動いているか、LAN がつながっているかを確かめてください"
                    )
                self._cond.wait(remaining)
            return self._frame.copy()

    @property
    def frame_count(self) -> int:
        """これまでに受け取った枚数"""
        return self._count

    @property
    def connect_count(self) -> int:
        """これまでにつないだ回数（つなぎ直すと増える）"""
        return self._connects

    def close(self) -> None:
        self._stop.set()
        self._thread.join(timeout=self.read_timeout_s + 1.0)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # ---- 裏で受け取り続ける ----

    def _run(self) -> None:
        wait = 0.5
        while not self._stop.is_set():
            try:
                with self._opener.open(self.url, timeout=self.read_timeout_s) as resp:
                    self._connects += 1
                    parser = MjpegParser()
                    wait = 0.5
                    while not self._stop.is_set():
                        chunk = resp.read1(65536)
                        if not chunk:
                            raise ConnectionError("配信が終わりました")
                        frames = parser.feed(chunk)
                        if frames:
                            # 古いものは捨て、いちばん新しい 1 枚だけ使う
                            self._publish(frames[-1])
            except Exception as e:
                with self._cond:
                    self._error = f"{type(e).__name__}: {e}"
                logger.debug("カメラ: つなぎ直します（%s）", self._error)
                self._stop.wait(wait)
                wait = min(wait * 2, 3.0)

    def _publish(self, jpg: bytes) -> None:
        image = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)
        # 壊れた 1 枚は捨てる
        if image is None:
            return
        with self._cond:
            self._frame = image
            self._count += 1
            self._error = None
            self._cond.notify_all()


# ---- 単体で映像を見る ----


def save_snapshot(image: np.ndarray, save_dir: Path) -> Path:
    save_dir.mkdir(parents=True, exist_ok=True)
    path = save_dir / f"g1_head_{datetime.now():%Y%m%d-%H%M%S-%f}.jpg"
    cv2.imwrite(str(path), image)
    return path


def roi_fraction(rect, shape) -> list[float]:
    """画素の枠 (x, y, w, h) を、画像の幅・高さに対する割合 [左, 上, 右, 下] にする"""
    x, y, w, h = rect
    H, W = shape[:2]
    return [
        round(x / W, 3),
        round(y / H, 3),
        round((x + w) / W, 3),
        round((y + h) / H, 3),
    ]


def view(camera: UnitreeLiveCamera, save_dir: Path) -> int:
    print("映像を表示します（q / Esc で終了、s で静止画を保存、r で検査位置を囲む）")
    title = "G1 head camera  (q: quit / s: save / r: roi)"
    # 途切れても画面が固まらないよう、短く待つ
    camera.timeout_s = min(camera.timeout_s, 1.0)
    last, fps, n, t0 = None, 0.0, 0, time.monotonic()
    waiting = False
    while True:
        try:
            image = camera.capture()
            last, waiting = image, False
            n += 1
        except RuntimeError as e:
            # 届くまで待ち続ける（つなぎ直しは裏で続いている）
            if not waiting:
                print(e)
                print("つなぎ直しています…（q / Esc / Ctrl+C で終了）")
            waiting, image = True, None
        now = time.monotonic()
        if now - t0 >= 1.0:
            fps, n, t0 = n / (now - t0), 0, now
        if last is not None:
            vis = last.copy()
            h, w = vis.shape[:2]
            text = (
                f"{w}x{h}  {fps:.1f} fps"
                if image is not None
                else "waiting for stream..."
            )
            cv2.putText(
                vis, text, (10, 25), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 0), 2
            )
            try:
                cv2.imshow(title, vis)
            except cv2.error:
                print(
                    "この OpenCV は画面を出せません。--check で静止画を保存するか、"
                    f"ブラウザで {camera.url} を開いてください"
                )
                return 1
        key = cv2.waitKey(1) & 0xFF
        if key in (ord("q"), 27):
            return 0
        if key == ord("s") and last is not None:
            print(f"保存しました: {save_snapshot(last, save_dir)}")
        if key == ord("r") and last is not None:
            print("検査位置をマウスで囲み、Enter（やめるときは c）")
            x, y, w, h = cv2.selectROI(title, last, showCrosshair=True)
            if w and h:
                print(f"inspection_roi: {roi_fraction((x, y, w, h), last.shape)}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="G1 の頭のカメラのライブ映像を見る")
    parser.add_argument("--url", default=DEFAULT_URL, help="PC2 の配信の場所")
    parser.add_argument(
        "--check",
        action="store_true",
        help="1 枚だけ受け取り、大きさを表示して保存して終わる（画面は出さない）",
    )
    parser.add_argument(
        "--save-dir", default="outputs/snapshots", help="静止画の保存先"
    )
    parser.add_argument("--timeout", type=float, default=10.0, help="映像を待つ秒数")
    args = parser.parse_args(argv)

    camera = UnitreeLiveCamera(args.url, timeout_s=args.timeout)
    try:
        if args.check:
            image = camera.capture()
            h, w = image.shape[:2]
            path = save_snapshot(image, Path(args.save_dir))
            print(f"受け取りました: 幅 {w} x 高さ {h} → {path}")
            return 0
        return view(camera, Path(args.save_dir))
    except RuntimeError as e:
        print(e)
        return 1
    except KeyboardInterrupt:
        return 0
    finally:
        camera.close()
        if not args.check:
            cv2.destroyAllWindows()


if __name__ == "__main__":
    sys.exit(main())

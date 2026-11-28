"""G1 の頭のカメラ（RealSense のカラー）の映像を、LAN に配信する。★G1 の中の PC（PC2）で動かす

このリポジトリの pixi 環境では動かさない。PC2 にこのファイルだけをコピーして使う。
条件（ハッカソンの決まり）: ホームディレクトリの中だけで動かす。sudo は使わない。OS・ドライバーは変えない。
  pyrealsense2 は使わず、カメラのふつうの口（/dev/videoN）を OpenCV で読む。

使い方（PC2、teleimager の環境で）:
    conda activate teleimager
    python cam_stream.py 4                       # 4 = カラーの口の番号（find_camera.py で探す。再起動で変わることがある）
    python cam_stream.py 4 --width 1280 --height 720   # ラベルの字を読みやすくする
受け取り（Mac）: http://192.168.123.164:8080/stream（映像）、/snapshot.jpg（静止画）
    このリポジトリでは camera/unitree_live.py が受け取る（pixi run live で見られる）
"""

import argparse
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import cv2

ap = argparse.ArgumentParser(
    description="G1 の頭のカメラの映像を MJPEG で配信する（PC2 で実行）"
)
ap.add_argument(
    "device",
    nargs="?",
    type=int,
    default=4,
    help="カメラの口の番号（/dev/videoN の N）",
)
ap.add_argument("--width", type=int, default=640)
ap.add_argument("--height", type=int, default=480)
ap.add_argument("--port", type=int, default=8080)
ap.add_argument("--quality", type=int, default=80, help="JPEG の画質（1〜100）")
a = ap.parse_args()

cap = cv2.VideoCapture(a.device)
cap.set(cv2.CAP_PROP_FRAME_WIDTH, a.width)
cap.set(cv2.CAP_PROP_FRAME_HEIGHT, a.height)
if not cap.isOpened():
    sys.exit(f"camera {a.device} open failed")
jpg = None


def grab():
    global jpg
    while True:
        ok, f = cap.read()
        if ok:
            buf = cv2.imencode(".jpg", f, [cv2.IMWRITE_JPEG_QUALITY, a.quality])[1]
            jpg = buf.tobytes()
        else:
            time.sleep(0.5)


threading.Thread(target=grab, daemon=True).start()


class H(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if jpg is None:
            return self.send_error(503, "no frame yet")
        if self.path.startswith("/snapshot"):
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.end_headers()
            self.wfile.write(jpg)
            return
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
        self.end_headers()
        last = None
        try:
            while True:
                if jpg is not last:
                    last = jpg
                    self.wfile.write(
                        b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n"
                        % len(last)
                        + last
                        + b"\r\n"
                    )
                time.sleep(0.03)
        except (BrokenPipeError, ConnectionResetError):
            pass


print(
    f"camera {a.device} ({a.width}x{a.height}) -> http://0.0.0.0:{a.port}/stream , /snapshot.jpg  (Ctrl+C to stop)"
)
ThreadingHTTPServer(("0.0.0.0", a.port), H).serve_forever()

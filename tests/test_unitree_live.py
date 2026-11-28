"""頭のカメラのライブ映像のテスト（G1 は使わず、手元に小さな MJPEG の配信を立てる）"""

import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import cv2
import numpy as np
import pytest

from camera import unitree_live
from camera.unitree_live import MjpegParser, UnitreeLiveCamera


def make_jpeg(value: int, width: int = 64, height: int = 48) -> bytes:
    image = np.full((height, width, 3), (value, 0, 255 - value), dtype=np.uint8)
    return cv2.imencode(".jpg", image)[1].tobytes()


def part(jpg: bytes) -> bytes:
    """PC2 の cam_stream.py と同じ区切りで 1 枚ぶんを作る"""
    return (
        b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(jpg)
        + jpg
        + b"\r\n"
    )


class FakeStream:
    """手元の MJPEG 配信。frames_per_connection 枚送ったら切る（0 なら切らない）"""

    def __init__(self, frames_per_connection: int = 0, interval_s: float = 0.02):
        self.connections = 0
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                owner.connections += 1
                self.send_response(200)
                self.send_header(
                    "Content-Type", "multipart/x-mixed-replace; boundary=frame"
                )
                self.end_headers()
                n = 0
                try:
                    while not owner.stopped.is_set():
                        self.wfile.write(part(make_jpeg(n % 256)))
                        self.wfile.flush()
                        n += 1
                        if frames_per_connection and n >= frames_per_connection:
                            return  # 配信が途切れたことにする
                        time.sleep(interval_s)
                except (BrokenPipeError, ConnectionResetError):
                    pass

        self.stopped = threading.Event()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/stream"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.stopped.set()
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def stream():
    s = FakeStream()
    yield s
    s.close()


def unused_url() -> str:
    """だれも待っていない口（つながらない場所）"""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return f"http://127.0.0.1:{port}/stream"


def test_parser_cuts_frames_split_across_chunks():
    jpgs = [make_jpeg(10), make_jpeg(200)]
    data = b"".join(part(j) for j in jpgs)
    parser = MjpegParser()
    got = []
    for i in range(0, len(data), 7):  # 7 バイトずつ、区切りの途中で切って渡す
        got += parser.feed(data[i : i + 7])
    assert got == jpgs


def test_parser_ignores_broken_data():
    parser = MjpegParser(max_buffer=100)
    assert parser.feed(b"garbage \xff") == []
    assert (
        parser.feed(b"\xd8 no end" + b"x" * 200) == []
    )  # 終わりの印が来ないまま大きくなったら捨てる
    jpg = make_jpeg(50)
    assert parser.feed(part(jpg)) == [jpg]


def test_capture_returns_live_bgr_image(stream):
    with UnitreeLiveCamera(stream.url, timeout_s=3.0) as camera:
        image = camera.capture()
    assert image.shape == (48, 64, 3)
    assert image.dtype == np.uint8
    assert image[..., 2].mean() > 100  # 赤みのある画像（BGR の R）


def test_each_capture_waits_for_a_new_frame(stream):
    with UnitreeLiveCamera(stream.url, timeout_s=3.0) as camera:
        camera.capture()
        before = camera.frame_count
        camera.capture()
        assert camera.frame_count > before


def test_reconnects_when_stream_ends():
    s = FakeStream(frames_per_connection=2)
    try:
        with UnitreeLiveCamera(s.url, timeout_s=5.0) as camera:
            for _ in range(5):  # 2 枚ごとに切られても、つなぎ直して受け取り続ける
                camera.capture()
            assert camera.connect_count >= 2
    finally:
        s.close()


def test_capture_raises_when_no_stream():
    camera = UnitreeLiveCamera(unused_url(), timeout_s=0.5)
    with camera, pytest.raises(RuntimeError, match="届きません"):
        camera.capture()


def test_check_saves_one_snapshot(stream, tmp_path, capsys):
    assert (
        unitree_live.main(["--url", stream.url, "--check", "--save-dir", str(tmp_path)])
        == 0
    )
    saved = list(tmp_path.glob("g1_head_*.jpg"))
    assert len(saved) == 1
    assert cv2.imread(str(saved[0])).shape == (48, 64, 3)
    assert "幅 64 x 高さ 48" in capsys.readouterr().out


def test_check_fails_without_stream(tmp_path):
    args = [
        "--url",
        unused_url(),
        "--check",
        "--timeout",
        "0.5",
        "--save-dir",
        str(tmp_path),
    ]
    assert unitree_live.main(args) == 1
    assert list(tmp_path.iterdir()) == []

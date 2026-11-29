"""G1 の道具（g1.py）のテスト（G1・LAN は使わず、確かめる先を差し替える）"""

import socket
import sys
from pathlib import Path

import numpy as np
import pytest

import g1

ROOT = Path(__file__).parent.parent


def config(env, **kwargs):
    """カメラと認識はモック、動作は arm_clip（代わり）"""
    return {
        "camera": "mock",
        "part_detector": "mock",
        "label_reader": "mock",
        "motion": "arm_clip",
        "label_map": "configs/label_map_g1.yaml",
        "mock": {"scenario": [{"part": "0", "label": "1"}]},
        "arm_clip": env.settings(),
        **kwargs,
    }


@pytest.mark.parametrize(
    ("tool", "script", "extra"),
    [
        ("arm", "arm_clip.py", ["--clips-dir"]),
        ("mode", "mode_switch.py", []),
        ("battery", "safety.py", []),
    ],
)
def test_tool_command_uses_env_python_and_interface(hackathon_env, tool, script, extra):
    cmd = g1.tool_command(tool, ["status"], config(hackathon_env))
    assert cmd[0] == sys.executable  # 配布環境の Python
    assert cmd[1] == str(ROOT / "robot" / script)
    assert cmd[2:4] == ["-i", "en7"]
    assert cmd[-1] == "status"
    if extra:
        assert cmd[4:6] == ["--clips-dir", str(hackathon_env.clips)]


@pytest.fixture
def connected(monkeypatch):
    """LAN・PC1・PC2・G1 がつながっていることにする。robot/ のツールの表示を変えられる"""
    replies = {"arm": (0, "腕: …\n電池: 63%"), "mode": (0, "今の状態の番号: 500")}
    monkeypatch.setattr(socket, "if_nametoindex", lambda name: 1)
    monkeypatch.setattr(g1, "source_ip", lambda host: "192.168.123.99")
    monkeypatch.setattr(g1, "ping", lambda host: True)
    monkeypatch.setattr(
        g1, "run_robot", lambda tool, args, cfg, timeout=30.0: replies[tool]
    )
    return replies


def test_check_passes_when_everything_is_connected(hackathon_env, connected, capsys):
    assert g1.check(config(hackathon_env)) == 0
    out = capsys.readouterr().out
    assert "[OK  ] 有線 LAN: en7、この Mac の IP 192.168.123.99" in out
    assert "[OK  ] G1 の状態と電池: 関節の状態が届きます。電池 63%" in out
    assert (
        "[OK  ] 腕の動きの登録: hand_over_right ← push_right、return_left ← push_left"
        in out
    )
    assert hackathon_env.calls() == []  # 確かめるだけで、腕は動かさない


@pytest.mark.parametrize(
    ("tool", "reply", "message"),
    [
        ("arm", (0, "電池: 18%"), "電池 18%"),
        (
            "arm",
            (1, "G1の関節の状態（rt/lowstate）が届きません。"),
            "G1 とつながりません",
        ),
        ("mode", (0, "今の状態の番号: 1"), "ダンピング"),
    ],
)
def test_check_reports_problems(hackathon_env, connected, capsys, tool, reply, message):
    connected[tool] = reply
    assert g1.check(config(hackathon_env)) == 1
    out = capsys.readouterr().out
    assert message in out
    assert "NG" in out


def test_check_reports_wrong_lan(hackathon_env, connected, monkeypatch, capsys):
    monkeypatch.setattr(g1, "source_ip", lambda host: "192.168.1.20")
    assert g1.check(config(hackathon_env)) == 1
    assert "192.168.123.99 にする" in capsys.readouterr().out


def test_missing_env_python_is_reported(tmp_path, capsys):
    cfg = {"arm_clip": {"env_dir": str(tmp_path / "nowhere"), "interface": "en7"}}
    assert g1.run_tool("arm", ["status"], cfg) == 1
    assert "pixi install" in capsys.readouterr().out


# ---- 検査位置を決める（pixi run g1 roi） ----


def test_roi_from_box_widens_and_clamps():
    shape = (720, 1280, 3)
    assert g1.roi_from_box([600, 400, 700, 480], shape, 0.5) == [0.43, 0.5, 0.586, 0.722]
    assert g1.roi_from_box([0, 0, 100, 100], shape, 0.5) == [0.0, 0.0, 0.117, 0.208]


def test_write_roi_changes_only_that_line(tmp_path):
    cfg = tmp_path / "g1.yaml"
    cfg.write_text("camera: x # カメラ\ninspection_roi: [0.0, 0.0, 1.0, 1.0]\nyolo:\n  min_confidence: 0.3 # 下げた\n", encoding="utf-8")
    g1.write_roi(cfg, [0.43, 0.5, 0.586, 0.722])
    assert cfg.read_text(encoding="utf-8") == (
        "camera: x # カメラ\ninspection_roi: [0.43, 0.5, 0.586, 0.722]\nyolo:\n  min_confidence: 0.3 # 下げた\n"
    )


class _Boxes:
    def __init__(self, n):
        self.cls = [0] * n


class _FakeDetector:
    min_confidence = 0.3

    def __init__(self, box, n=1):
        self.box, self._n = box, n
        self._model = self

    def detect(self, image):
        return None if self.box is None else "0"

    def box_for(self, image):
        return self.box

    def predict(self, image, **kwargs):
        return [type("R", (), {"boxes": _Boxes(self._n)})()]


class _FakeCamera:
    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def capture(self):
        return np.zeros((720, 1280, 3), np.uint8)


def _run_roi(monkeypatch, tmp_path, detector, argv=()):
    import camera.unitree_live

    cfg_path = tmp_path / "g1.yaml"
    cfg_path.write_text("inspection_roi: [0.0, 0.0, 1.0, 1.0]\n", encoding="utf-8")
    seen = {}

    def fake_build(cfg):
        seen["roi"] = cfg["inspection_roi"]
        return detector, None, {}

    monkeypatch.setattr(g1, "build_perception", fake_build)
    monkeypatch.setattr(camera.unitree_live, "UnitreeLiveCamera", _FakeCamera)
    monkeypatch.setattr(g1, "ROOT", tmp_path)
    code = g1.set_roi(list(argv), {"inspection_roi": [0.1, 0.1, 0.2, 0.2]}, cfg_path)
    return code, cfg_path.read_text(encoding="utf-8"), seen


def test_set_roi_writes_config_from_detected_part(monkeypatch, tmp_path):
    code, text, seen = _run_roi(monkeypatch, tmp_path, _FakeDetector([600, 400, 700, 480]))
    assert code == 0 and seen["roi"] is None  # 画像全体から探す
    assert text == "inspection_roi: [0.43, 0.5, 0.586, 0.722]\n"
    assert (tmp_path / "outputs" / "snapshots" / "roi_check.jpg").is_file()


def test_set_roi_dry_run_and_missing_part(monkeypatch, tmp_path):
    code, text, _ = _run_roi(monkeypatch, tmp_path, _FakeDetector([600, 400, 700, 480]), ["--dry-run"])
    assert code == 0 and text == "inspection_roi: [0.0, 0.0, 1.0, 1.0]\n"
    code, text, _ = _run_roi(monkeypatch, tmp_path, _FakeDetector(None))
    assert code == 1 and text == "inspection_roi: [0.0, 0.0, 1.0, 1.0]\n"

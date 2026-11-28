"""テストで共通に使う、humanoid_hackathon_env の代わり（G1 は使わない）"""

import json
import sys
from pathlib import Path

import pytest

# arm_clip.py の代わり: 受け取った引数を calls.jsonl に書き、FAKE_ARM_CLIP に応じて終わる
FAKE_ARM_CLIP = """
import json, os, sys, time
from pathlib import Path
log = Path(__file__).with_name("calls.jsonl")
def write(rec):
    with log.open("a") as f:
        f.write(json.dumps(rec) + "\\n")
write({"args": sys.argv[1:], "cwd": os.getcwd(),
       "pixi": sorted(k for k in os.environ if k.startswith("PIXI_"))})
mode = os.environ.get("FAKE_ARM_CLIP", "ok")
if mode == "slow":
    try:
        time.sleep(30)
    except KeyboardInterrupt:
        write({"interrupted": True})   # 本物は、ここで来た道を戻って腕を返す
        sys.exit(3)
sys.exit({"ok": 0, "collision": 2, "refused": 1}[mode])
"""


class FakeHackathonEnv:
    """scripts/arm_clip.py（代わり）と、記録した動き push_right（姿勢 10 個）・push_left（11 個）"""

    def __init__(self, root: Path):
        self.path = root / "humanoid_hackathon_env"
        self.clips = self.path / "scripts" / "data" / "clips"
        self.clips.mkdir(parents=True)
        (self.path / "scripts" / "arm_clip.py").write_text(
            FAKE_ARM_CLIP, encoding="utf-8"
        )
        for name, n in (("push_right", 10), ("push_left", 11)):
            clip = {
                "name": name,
                "created": "2026-11-28 18:00",
                "home": [0.0] * 14,
                "keys": [[0.1] * 14] * n,
                "kp": 50.0,
            }
            (self.clips / f"{name}.json").write_text(json.dumps(clip), encoding="utf-8")

    def calls(self) -> list[dict]:
        """arm_clip.py（代わり）が呼ばれた記録"""
        log = self.path / "scripts" / "calls.jsonl"
        if not log.exists():
            return []
        return [
            json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()
        ]

    def played(self) -> list[str]:
        """再生した記録の名前（呼ばれた順）"""
        return [c["args"][1] for c in self.calls() if "args" in c]

    @property
    def script(self) -> Path:
        return self.path / "scripts" / "arm_clip.py"

    def settings(self, **kwargs) -> dict:
        """configs/g1.yaml の arm_clip と同じ形（arm_clip.py と記録は、この代わりを使う）"""
        return {
            "env_dir": str(self.path),
            "clip_dir": str(self.clips),
            "python": sys.executable,
            "script": str(self.script),
            "clips": {"hand_over_right": "push_right", "return_left": "push_left"},
            **kwargs,
        }

    def remove_clip(self, name: str) -> None:
        (self.clips / f"{name}.json").unlink()


@pytest.fixture
def hackathon_env(tmp_path) -> FakeHackathonEnv:
    return FakeHackathonEnv(tmp_path)

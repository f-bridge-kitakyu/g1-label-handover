"""記録した腕の動きの再生のテスト（G1 は使わず、arm_clip.py の代わりの小さなスクリプトを動かす）"""

import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from motion import arm_clip_player
from motion.arm_clip_player import ArmClipPlayer
from pipeline import MATCH_CLIP, MISMATCH_CLIP

ROOT = Path(__file__).parent.parent
CLIPS = {MATCH_CLIP: "push_right", MISMATCH_CLIP: "push_left"}


def make_player(env, **kwargs) -> ArmClipPlayer:
    return ArmClipPlayer(**env.settings(**kwargs))


def test_g1_config_registers_push_clips():
    with open(ROOT / "configs" / "g1.yaml", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    assert cfg["motion"] == "arm_clip"
    # 一致 → 右へ押し出す = push_right、不一致 → 左へ押し戻す = push_left（または高さを直した push_left_up）
    clips = cfg["arm_clip"]["clips"]
    assert clips[MATCH_CLIP] == "push_right"
    assert clips[MISMATCH_CLIP] in ("push_left", "push_left_up")
    for name in clips.values():
        assert (ROOT / "motion" / "clips" / f"{name}.json").is_file()
    collision = cfg["arm_clip"].get("collision")
    assert collision is None or 0.1 <= collision <= 0.35  # 初期値より緩くしない
    assert set(arm_clip_player.REQUIRED_CLIPS) == {MATCH_CLIP, MISMATCH_CLIP}
    assert 0 < cfg["arm_clip"]["speed"] <= 0.5  # 最初は遅く
    assert cfg["arm_clip"]["clip_dir"] == "motion/clips"


@pytest.mark.parametrize(("name", "poses"), [("push_right", 11), ("push_left", 10)])
def test_recorded_clips_are_in_repo(name, poses):
    """clone すればそのまま再生できるよう、記録がリポジトリに入っている"""
    path = ROOT / "motion" / "clips" / f"{name}.json"
    assert arm_clip_player.clip_problem(path) is None
    clip = json.loads(path.read_text(encoding="utf-8"))
    assert len(clip["keys"]) == poses
    assert clip["kp"] <= 80  # arm_clip.py の上限


def test_repo_arm_clip_reads_repo_clips():
    """リポジトリの robot/arm_clip.py が、motion/clips/ の記録を読める（show と list は G1 につながない）"""
    tool = [sys.executable, str(ROOT / "robot" / "arm_clip.py")]
    clips = ["--clips-dir", str(ROOT / "motion" / "clips")]
    shown = subprocess.run(
        [*tool, "show", "push_right", *clips],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "push_right: 姿勢 11 個" in shown.stdout
    listed = subprocess.run(
        [*tool, "list", *clips], capture_output=True, text=True, check=True
    )
    assert "push_left: 姿勢 10 個" in listed.stdout
    assert "push_right: 姿勢 11 個" in listed.stdout


def test_default_uses_repo_arm_clip_and_clips(hackathon_env):
    settings = hackathon_env.settings()
    del settings["script"], settings["clip_dir"]
    player = ArmClipPlayer(**settings)
    assert player.script == ROOT / "robot" / "arm_clip.py"
    assert player.clip_dir == ROOT / "motion" / "clips"


@pytest.mark.parametrize(
    ("clip", "name"), [(MATCH_CLIP, "push_right"), (MISMATCH_CLIP, "push_left")]
)
def test_play_runs_recorded_clip(hackathon_env, clip, name):
    make_player(hackathon_env).play(clip)
    (call,) = hackathon_env.calls()
    assert call["args"] == [
        "play", name, "-i", "en7", "--clips-dir", str(hackathon_env.clips),
        "--real", "--yes", "--quiet", "--voice", "both", "--speed", "0.5",
    ]  # fmt: skip
    assert Path(call["cwd"]).resolve() == ROOT.resolve()


def test_child_does_not_see_this_repo_pixi_env(hackathon_env, monkeypatch):
    monkeypatch.setenv(
        "PIXI_PROJECT_MANIFEST", "/somewhere/g1-label-handover/pixi.toml"
    )
    make_player(hackathon_env).play(MATCH_CLIP)
    assert hackathon_env.calls()[0]["pixi"] == []


def test_unknown_clip_is_refused(hackathon_env):
    with pytest.raises(ValueError, match="登録されていない"):
        make_player(hackathon_env).play("wave_hand")
    assert hackathon_env.calls() == []


@pytest.mark.parametrize(
    ("mode", "message"),
    [("collision", "当たった"), ("refused", "動く前に止まりました")],
)
def test_failure_stops_the_run(hackathon_env, monkeypatch, mode, message):
    monkeypatch.setenv("FAKE_ARM_CLIP", mode)
    with pytest.raises(RuntimeError, match=message):
        make_player(hackathon_env).play(MISMATCH_CLIP)


def test_timeout_sends_ctrl_c_and_waits_for_return(hackathon_env, monkeypatch):
    monkeypatch.setenv("FAKE_ARM_CLIP", "slow")
    with pytest.raises(RuntimeError, match="止めました"):
        make_player(hackathon_env, timeout_s=1.0).play(MATCH_CLIP)
    # 強制終了ではなく Ctrl+C を送り、戻り終わるのを待った
    assert hackathon_env.calls()[-1] == {"interrupted": True}


def test_missing_recording_is_reported_before_moving(hackathon_env):
    hackathon_env.remove_clip("push_left")
    with pytest.raises(ValueError, match="push_left.*g1 arm teach push_left"):
        make_player(hackathon_env)
    assert hackathon_env.calls() == []


def test_broken_clip_is_refused(hackathon_env):
    (hackathon_env.clips / "push_left.json").write_text('{"home": [0, 1], "keys": []}')
    with pytest.raises(ValueError, match="push_left が読めません"):
        make_player(hackathon_env)


def test_missing_env_is_reported(tmp_path):
    with pytest.raises(ValueError) as e:
        ArmClipPlayer(env_dir=str(tmp_path / "nowhere"), clips=CLIPS)
    assert "配布環境の Python がありません" in str(e.value)
    assert "pixi install" in str(e.value)


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"speed": 1.5}, "speed"),
        ({"speed": 0}, "speed"),
        ({"interface": ""}, "interface"),
        ({"voice": "loud"}, "voice"),
        ({"collision": 0.05}, "collision"),
        ({"collision": 0.8}, "collision"),
        ({"clips": {MATCH_CLIP: "push_right"}}, MISMATCH_CLIP),
    ],
)
def test_bad_settings_are_refused(hackathon_env, kwargs, message):
    with pytest.raises(ValueError, match=message):
        make_player(hackathon_env, **kwargs)


def test_cli_shows_registration_without_moving(hackathon_env, tmp_path, capsys):
    cfg = tmp_path / "g1.yaml"
    cfg.write_text(
        yaml.safe_dump({"arm_clip": hackathon_env.settings()}), encoding="utf-8"
    )
    assert arm_clip_player.main(["--config", str(cfg)]) == 0
    out = capsys.readouterr().out
    assert "hand_over_right（一致 → 右へ押し出す） ← push_right: 姿勢 10 個" in out
    assert "return_left（不一致 → 左へ押し戻す） ← push_left: 姿勢 11 個" in out
    assert hackathon_env.calls() == []


def test_collision_is_passed_to_arm_clip(hackathon_env):
    """机を守るための、当たったと見なす差を arm_clip.py に渡す"""
    make_player(hackathon_env, collision=0.25).play(MISMATCH_CLIP)
    (call,) = hackathon_env.calls()
    assert call["args"][-2:] == ["--collision", "0.25"]

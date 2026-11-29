"""Working Sim のモーションデータ（.pkl / RobotMotion）を、実機の Unitree G1 で再生する

⚠ 実験的・実機未検証（2026-11-29）。
  - この版は rt/lowcmd で全身 29 軸に位置指令を送る。G1 のふだんのモードでは指令が無視され、腕は動かなかった
  - 低レベルのモードで動かすと脚にも指令が入るため、転倒の恐れがある。吊り下げ・スタッフ立ち会いなしでは使わない
  - 腕 14 軸だけを rt/arm_sdk に送る版も試したが、意図しない動きになったので戻した（関節の並び・角度の基準が
    pkl と G1 で合っているか未確認）
  本番のデモは motion: arm_clip（configs/g1.yaml）で動かす。

モーションキャプチャや Working Sim で記録した全身の動き（29DoF、100fps）を
unitree_sdk2py の LowCmd で G1 に送る。

使い方（pixi.toml に sim コマンドを登録する想定）:
    # 動作を確認するだけ（G1 は動かない）
    pixi run python motion/sim_motion_player.py --config configs/g1_sim_motion.yaml

    # 実機で再生
    pixi run python main.py --config configs/g1_sim_motion.yaml --real

設定（configs/g1_sim_motion.yaml の sim_motion セクション）:
    env_dir:   ~/humanoid_hackathon_env  # unitree_sdk2py が入った環境
    pkl_file:  motion/sim_clips/2611290001_Working Sim_RobotMotion.pkl
    fps:       100.0        # 上書き可。None なら pkl 内の値を使う
    speed:     1.0          # 再生速度の倍率（0 < speed ≦ 2.0）
    interface: en7          # G1 とつないだ有線 LAN
    kp:        60.0         # 位置制御ゲイン
    kd:        1.5          # 微分ゲイン
    timeout_s: 60.0         # 1 回の再生タイムアウト

このクラスは "play(clip_name: str)" を持つ。clip_name は g1_sim_motion.yaml の
clips に登録した名前 → pkl ファイルパスの辞書で引く。存在しない名前は ValueError。
hand_over_right と return_left の両方を同じ pkl にマップすれば、既存の pipeline と
そのまま繋がる（1 本の Working Sim データを常に再生する場合）。
"""

from __future__ import annotations

import logging
import math
import os
import sys
import time
from pathlib import Path

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent  # リポジトリ直下

# G1 の DoF 数（g1_29dof）
G1_DOF = 29

# unitree_sdk2py のモード定数（LowState.motorState[i].mode）
MODE_MOTOR = 0x01  # 位置制御


def resolve(path: str | Path) -> Path:
    p = Path(path).expanduser()
    return p if p.is_absolute() else ROOT / p


# ---- pkl の読み込み ----


def load_pkl(path: Path) -> dict:
    """RobotMotion の pkl を読む。untrusted なので -I 相当の制限はかけない（チームの録りのみ）"""
    import pickle

    with open(path, "rb") as f:
        data = pickle.load(f)
    if not isinstance(data, dict):
        raise ValueError(f"pkl の形式が違います（dict でありません）: {path}")
    if "dof_pos" not in data or "fps" not in data:
        raise ValueError(f"pkl に dof_pos / fps がありません: {path}")
    dof_pos = data["dof_pos"]
    if dof_pos.ndim != 2 or dof_pos.shape[1] != G1_DOF:
        raise ValueError(
            f"dof_pos の形が違います: {dof_pos.shape}（期待: (N, {G1_DOF})）"
        )
    return data


def check_pkl(path: Path) -> str | None:
    """pkl が正しく読めるか確かめる。正しければ None、問題があれば説明を返す"""
    try:
        load_pkl(path)
        return None
    except (OSError, ValueError, Exception) as e:
        return str(e)


# ---- 再生ロジック（unitree_sdk2py 依存） ----


def _replay_in_process(
    pkl_path: Path,
    interface: str,
    fps: float,
    speed: float,
    kp: float,
    kd: float,
    timeout_s: float,
) -> None:
    """同プロセスで unitree_sdk2py を使って再生する（humanoid_hackathon_env から呼ぶこと）"""
    try:
        # G1 用: unitree_hg (Humanoid Gen) の LowCmd を使う
        from unitree_sdk2py.core.channel import (
            ChannelFactoryInitialize,
            ChannelPublisher,
        )
        from unitree_sdk2py.idl.default import unitree_hg_msg_dds__LowCmd_
        from unitree_sdk2py.idl.unitree_hg.msg.dds_ import LowCmd_, LowState_  # noqa: F401
        from unitree_sdk2py.utils.crc import CRC
    except ImportError as e:
        raise ImportError(
            "unitree_sdk2py が見つかりません。humanoid_hackathon_env の Python で実行してください。"
            f"（{e}）"
        ) from e

    import numpy as np

    data = load_pkl(pkl_path)
    dof_pos: np.ndarray = data["dof_pos"]  # (N, 29)
    src_fps: float = float(data["fps"])
    actual_fps = src_fps / speed
    dt = 1.0 / actual_fps

    logger.info(
        "再生開始: %s  フレーム数=%d  元fps=%.0f  速度=%.2f  → 実行fps=%.1f  所要時間=%.1f秒",
        pkl_path.name,
        len(dof_pos),
        src_fps,
        speed,
        actual_fps,
        len(dof_pos) / actual_fps,
    )

    # DDS 初期化（プロセスの最初に1回だけ）
    ChannelFactoryInitialize(0, interface)

    crc = CRC()

    # LowCmd パブリッシャー（G1 は rt/lowcmd トピック、型は LowCmd_）
    pub = ChannelPublisher("rt/lowcmd", LowCmd_)
    pub.Init()
    time.sleep(0.5)  # 接続待ち

    def make_cmd(q_target: np.ndarray) -> unitree_hg_msg_dds__LowCmd_:
        cmd = unitree_hg_msg_dds__LowCmd_()
        cmd.mode_pr = 0   # PR モード（Position + Rate）
        cmd.mode_machine = 0
        for i in range(G1_DOF):
            cmd.motor_cmd[i].mode = MODE_MOTOR
            cmd.motor_cmd[i].q = float(q_target[i])
            cmd.motor_cmd[i].dq = 0.0
            cmd.motor_cmd[i].tau = 0.0
            cmd.motor_cmd[i].kp = kp
            cmd.motor_cmd[i].kd = kd
        cmd.crc = crc.Crc(cmd)
        return cmd

    deadline = time.monotonic() + timeout_s
    for frame_i, q in enumerate(dof_pos):
        t0 = time.monotonic()
        if t0 > deadline:
            logger.warning("タイムアウト（%g 秒）で再生を中止しました", timeout_s)
            break
        cmd = make_cmd(q)
        pub.Write(cmd)
        elapsed = time.monotonic() - t0
        wait = dt - elapsed
        if wait > 0:
            time.sleep(wait)

    logger.info("再生完了: %d フレーム送信", frame_i + 1)


# ---- サブプロセス経由で呼ぶためのエントリポイント ----


def _subprocess_main() -> None:
    """subprocess として呼ばれたときのエントリ（humanoid_hackathon_env の Python から）"""
    import argparse

    parser = argparse.ArgumentParser(description="Working Sim モーション再生（内部用）")
    parser.add_argument("pkl_file")
    parser.add_argument("--interface", default="en7")
    parser.add_argument("--fps", type=float, default=None)
    parser.add_argument("--speed", type=float, default=1.0)
    parser.add_argument("--kp", type=float, default=60.0)
    parser.add_argument("--kd", type=float, default=1.5)
    parser.add_argument("--timeout-s", type=float, default=60.0, dest="timeout_s")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(message)s")

    pkl_path = Path(args.pkl_file)
    data = load_pkl(pkl_path)
    fps = args.fps if args.fps is not None else float(data["fps"])

    _replay_in_process(
        pkl_path=pkl_path,
        interface=args.interface,
        fps=fps,
        speed=args.speed,
        kp=args.kp,
        kd=args.kd,
        timeout_s=args.timeout_s,
    )


# ---- main.py から使う公開クラス ----


class SimMotionPlayer:
    """Working Sim / モーションキャプチャの pkl を再生するモーションプレーヤー

    インターフェースは ArmClipPlayer と同じ: play(clip_name) を 1 つだけ持つ。
    """

    def __init__(
        self,
        env_dir: str,
        clips: dict[str, str],
        interface: str = "en7",
        fps: float | None = None,
        speed: float = 1.0,
        kp: float = 60.0,
        kd: float = 1.5,
        timeout_s: float = 60.0,
        stop_wait_s: float = 30.0,
        python: str | None = None,
        pkl_dir: str = "motion/sim_clips",
    ):
        self.env_dir = Path(env_dir).expanduser()
        self.pkl_dir = resolve(pkl_dir)
        self.clips = dict(clips)
        self.interface = interface
        self.fps = float(fps) if fps is not None else None
        self.speed = float(speed)
        self.kp = float(kp)
        self.kd = float(kd)
        self.timeout_s = float(timeout_s)
        self.stop_wait_s = float(stop_wait_s)
        if python:
            self.python = Path(python).expanduser()
        else:
            self.python = self.env_dir / ".pixi" / "envs" / "default" / "bin" / "python"
        self.check()

    def check(self) -> None:
        problems = []
        if not 0 < self.speed <= 2.0:
            problems.append(f"speed は 0 より大きく 2.0 以下（今: {self.speed}）")
        if not self.interface:
            problems.append("interface（有線 LAN の名前）がありません")
        if not self.python.is_file():
            problems.append(
                f"配布環境の Python がありません: {self.python}"
                f"（env_dir を確かめ、{self.env_dir} で pixi install を実行してください）"
            )
        for clip, pkl_name in self.clips.items():
            path = self.pkl_path(pkl_name)
            if not path.is_file():
                problems.append(f"{clip} の pkl がありません: {path}")
                continue
            problem = check_pkl(path)
            if problem:
                problems.append(f"{clip} の pkl が読めません: {problem}")
        if problems:
            raise ValueError(
                "sim_motion の設定に問題があります:\n  - " + "\n  - ".join(problems)
            )

    def pkl_path(self, name: str) -> Path:
        p = Path(name)
        if p.is_absolute():
            return p
        if not p.suffix:
            p = p.with_suffix(".pkl")
        return self.pkl_dir / p

    def _build_env(self) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("PIXI_", "CONDA_"))}
        env["PATH"] = os.pathsep.join([str(self.python.parent), env.get("PATH", "")])
        env["PYTHONUNBUFFERED"] = "1"
        return env

    def _build_command(self, pkl_path: Path) -> list[str]:
        cmd = [
            str(self.python),
            str(Path(__file__).resolve()),
            str(pkl_path),
            "--interface", self.interface,
            "--speed", f"{self.speed:g}",
            "--kp", f"{self.kp:g}",
            "--kd", f"{self.kd:g}",
            "--timeout-s", f"{self.timeout_s:g}",
        ]
        if self.fps is not None:
            cmd += ["--fps", f"{self.fps:g}"]
        return cmd

    def play(self, clip: str) -> None:
        import signal
        import subprocess

        if clip not in self.clips:
            raise ValueError(
                f"登録されていない動作です: {clip}（登録: {', '.join(self.clips)}）"
            )
        pkl_name = self.clips[clip]
        path = self.pkl_path(pkl_name)
        logger.info("sim モーション再生: %s（pkl: %s、速度: %g）", clip, path.name, self.speed)

        cmd = self._build_command(path)
        proc = subprocess.Popen(
            cmd,
            cwd=ROOT,
            env=self._build_env(),
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
        try:
            code = proc.wait(timeout=self.timeout_s + 5.0)
        except subprocess.TimeoutExpired:
            self._stop(proc)
            raise RuntimeError(
                f"{clip} が {self.timeout_s:g} 秒で終わらないため止めました"
            ) from None
        except KeyboardInterrupt:
            self._stop(proc)
            raise RuntimeError(f"Ctrl+C で {clip} を止めました") from None
        if code != 0:
            raise RuntimeError(
                f"{clip} の再生がうまくいきませんでした（終了コード {code}）"
            )

    def _stop(self, proc) -> None:
        import signal
        import subprocess

        logger.warning("モーション再生を止めます")
        try:
            os.killpg(proc.pid, signal.SIGINT)
        except ProcessLookupError:
            return
        try:
            proc.wait(timeout=self.stop_wait_s)
        except (subprocess.TimeoutExpired, KeyboardInterrupt):
            logger.error("プロセスが止まらないため強制終了します")
            proc.kill()
            proc.wait()

    def describe(self) -> str:
        lines = [f"sim モーションの登録（pkl の場所: {self.pkl_dir}）:"]
        for clip, name in self.clips.items():
            path = self.pkl_path(name)
            if path.is_file():
                import pickle
                data = pickle.load(open(path, "rb"))
                n_frames = len(data.get("dof_pos", []))
                fps = float(data.get("fps", 100))
                dur = n_frames / fps
                lines.append(
                    f"  {clip} ← {name}: {n_frames}フレーム / {fps:.0f}fps"
                    f" / 約{dur:.1f}秒  (速度{self.speed:g}倍 → 約{dur/self.speed:.1f}秒)"
                )
            else:
                lines.append(f"  {clip} ← {name}: ファイルが見つかりません ({path})")
        lines.append(f"  有線LAN: {self.interface}  kp={self.kp}  kd={self.kd}")
        lines.append(f"  配布環境: {self.python}")
        return "\n".join(lines)


# ---- スタンドアロン動作 ----

if __name__ == "__main__":
    if len(sys.argv) >= 2 and not sys.argv[1].startswith("--"):
        logging.basicConfig(level=logging.INFO, format="%(message)s")
        _subprocess_main()
        sys.exit(0)

    import argparse
    import yaml

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description="sim モーション設定の確認（G1 は動かない）")
    parser.add_argument("--config", default="configs/g1_sim_motion.yaml")
    args = parser.parse_args()

    cfg_path = resolve(args.config)
    with open(cfg_path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)

    try:
        player = SimMotionPlayer(**cfg["sim_motion"])
    except ValueError as e:
        print(e)
        sys.exit(1)
    print(player.describe())
    sys.exit(0)

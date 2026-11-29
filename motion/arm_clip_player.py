"""手で教えて記録した腕の動き（motion/clips/ の記録）を、実機の G1 で再生する

記録と再生のツールは、このリポジトリの robot/arm_clip.py。unitree_sdk2py と CycloneDDS が要るので、
ハッカソンの配布環境 humanoid_hackathon_env の Python で、別のプロセスとして動かす
（このリポジトリの環境には unitree_sdk2py を入れない）。手で打つときの
    pixi run g1 arm play push_right --real --speed 0.5
と同じことを、照合の結果に合わせて行う。

登録している動き（configs/g1.yaml の arm_clip.clips で変えられる。どちらも左手で押す）:
    hand_over_right（一致 → 右へ押し出す）   ← motion/clips/push_right.json
    return_left（不一致 → 左へ押し戻す）     ← motion/clips/push_left.json

安全の決まりは arm_clip.py が守る:
    脚には命令を送らない / 記録したときの初期姿勢に移ってから動き、最後も初期姿勢に戻る /
    当たったら止めて来た道を戻る / 電池 20% 以下なら動かさない・止めて知らせる /
    最後に腕を G1 の制御へゆっくり返す
このクラスは結果（終了コード）を見て、うまくいかなければ例外にする（main.py が止める）。
Ctrl+C や時間切れのときは、arm_clip.py に Ctrl+C を送り、初期姿勢に戻るのを待つ。

記録し直す（再学習の）手順は、README の「腕の動きを記録し直す（再学習）」にある。
pixi run g1 arm teach push_right --real で、motion/clips/ に直接記録し直せる。

登録の確認（G1 は動かない）:
    pixi run clips
"""

import argparse
import json
import logging
import math
import os
import signal
import subprocess
import sys
from pathlib import Path

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent  # リポジトリ直下
ARM_CLIP = ROOT / "robot" / "arm_clip.py"
ARM_JOINTS = 14  # 左腕 7 + 右腕 7

# pipeline.py の MATCH_CLIP / MISMATCH_CLIP。どちらも登録されていないと動かさない
REQUIRED_CLIPS = {
    "hand_over_right": "一致 → 右へ押し出す",
    "return_left": "不一致 → 左へ押し戻す",
}

# arm_clip.py の終了コードの意味
EXIT_MEANING = {
    1: "動く前に止まりました（接続・モード・電池・記録の確かめで中止。上の表示を見てください）",
    2: "腕が何かに当たったので、止めて初期姿勢に戻りました",
    3: "電池の残量が少ない、または Ctrl+C で止めて、初期姿勢に戻りました",
}


# ---- 配布環境の Python と、記録の場所 ----


def env_python(env_dir: str | Path, python: str | None = None) -> Path:
    """humanoid_hackathon_env の Python（unitree_sdk2py が入っている）"""
    if python:
        return Path(python).expanduser()
    return Path(env_dir).expanduser() / ".pixi" / "envs" / "default" / "bin" / "python"


def robot_env(python: Path) -> dict[str, str]:
    """このリポジトリの pixi 環境の変数を外し、配布環境の Python を先に使う"""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PIXI_", "CONDA_"))}
    env["PATH"] = os.pathsep.join([str(python.parent), env.get("PATH", "")])
    env["PYTHONUNBUFFERED"] = "1"  # 表示の順番がずれないように
    return env


def resolve(path: str | Path) -> Path:
    """相対パスはリポジトリ直下から"""
    p = Path(path).expanduser()
    return p if p.is_absolute() else ROOT / p


def clip_problem(path: Path) -> str | None:
    """記録の形が arm_clip.py の記録として正しいかを確かめる。正しければ None"""
    try:
        clip = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return f"{path}（{e}）"
    poses = [clip.get("home")] + list(clip.get("keys") or [])
    if len(poses) < 2:
        return f"{path}（姿勢がありません）"
    for q in poses:
        if not isinstance(q, list) or len(q) != ARM_JOINTS:
            return f"{path}（1 つの姿勢は {ARM_JOINTS} 個の角度です）"
        if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in q):
            return f"{path}（角度に数字でないものがあります）"
    return None


class ArmClipPlayer:
    def __init__(
        self,
        env_dir: str,
        clips: dict[str, str],
        interface: str = "en7",
        speed: float = 0.5,
        voice: str = "both",
        clip_dir: str = "motion/clips",
        python: str | None = None,
        script: str | None = None,
        timeout_s: float = 180.0,
        stop_wait_s: float = 60.0,
        collision: float | None = None,
    ):
        """env_dir: humanoid_hackathon_env の場所 / clips: 動作名 → 記録の名前
        interface: G1 とつないだ有線 LAN の名前 / speed: 再生の速さの倍率（0 より大きく 1.0 以下）
        voice: 当たった・電池が少ないときの知らせ（mac / g1 / both / none）。ふだんの声は出さない
        clip_dir: 記録の場所（相対パスはリポジトリ直下から）
        python: 配布環境の Python（省略時は env_dir/.pixi/envs/default/bin/python）
        script: arm_clip.py（省略時は robot/arm_clip.py。テストで差し替える）
        timeout_s: 1 回の再生がこれより長くかかったら止める
        collision: 当たったと見なす、目標と実際の角度の差（rad）。省略時は arm_clip.py の初期値（0.35）。
                   小さくすると、机に押し付けたときに早く止まって戻る（机を守る）
        """
        self.env_dir = Path(env_dir).expanduser()
        self.python = env_python(self.env_dir, python)
        self.script = resolve(script) if script else ARM_CLIP
        self.clip_dir = resolve(clip_dir)
        self.clips = dict(clips)
        self.interface = interface
        self.speed = float(speed)
        self.voice = voice
        self.timeout_s = timeout_s
        self.stop_wait_s = stop_wait_s
        self.collision = None if collision is None else float(collision)
        self.check()

    def check(self) -> None:
        """動かす前に、設定と記録がそろっているかを確かめる（G1 には何も送らない）"""
        problems = []
        if not 0 < self.speed <= 1.0:
            problems.append(
                f"speed は 0 より大きく 1.0 以下にしてください（今: {self.speed}）"
            )
        if not self.interface:
            problems.append(
                "interface（G1 とつないだ有線 LAN の名前。例: en7）がありません"
            )
        if self.voice not in ("mac", "g1", "both", "none"):
            problems.append(
                f"voice は mac / g1 / both / none のどれかです（今: {self.voice}）"
            )
        if self.collision is not None and not 0.1 <= self.collision <= 0.5:
            problems.append(
                f"collision は 0.1 以上 0.5 以下にしてください（今: {self.collision}）"
            )
        for clip in REQUIRED_CLIPS:
            if clip not in self.clips:
                problems.append(f"動作 {clip} に、再生する記録が登録されていません")
        if not self.script.is_file():
            problems.append(f"arm_clip.py がありません: {self.script}")
        if not self.python.is_file():
            problems.append(
                f"配布環境の Python がありません: {self.python}"
                f"（env_dir を確かめ、{self.env_dir} で pixi install を実行してください）"
            )
        for clip, name in self.clips.items():
            path = self.clip_path(name)
            if not path.is_file():
                problems.append(
                    f"{clip} に登録した記録 {name} がありません: {path}"
                    f"（pixi run g1 arm teach {name} --real で記録してください）"
                )
                continue
            problem = clip_problem(path)
            if problem:
                problems.append(f"{clip} に登録した記録 {name} が読めません: {problem}")
        if problems:
            raise ValueError(
                "腕の動きの設定に問題があります:\n  - " + "\n  - ".join(problems)
            )

    def clip_path(self, name: str) -> Path:
        return self.clip_dir / f"{name}.json"

    def command(self, name: str) -> list[str]:
        """arm_clip.py で記録を再生するコマンド（始めの確認は main.py の --real で済ませてある）"""
        return [
            str(self.python),
            str(self.script),
            "play",
            name,
            "-i",
            self.interface,
            "--clips-dir",
            str(self.clip_dir),
            "--real",
            "--yes",
            "--quiet",
            "--voice",
            self.voice,
            "--speed",
            f"{self.speed:g}",
        ] + ([] if self.collision is None else ["--collision", f"{self.collision:g}"])

    def play(self, clip: str) -> None:
        if clip not in self.clips:
            raise ValueError(
                f"登録されていない動作です: {clip}（登録: {', '.join(self.clips)}）"
            )
        name = self.clips[clip]
        logger.info("動作を再生: %s（記録 %s、速さ %g）", clip, name, self.speed)
        # 別のセッションで動かす: 端末の Ctrl+C はこちらで受けて、arm_clip.py が戻り終わるまで待つ
        proc = subprocess.Popen(
            self.command(name),
            cwd=ROOT,
            env=robot_env(self.python),
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
        try:
            code = proc.wait(timeout=self.timeout_s)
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
                f"{clip}（記録 {name}）の再生がうまくいきませんでした: 終了コード {code}。"
                + EXIT_MEANING.get(code, "")
            )

    def _stop(self, proc: subprocess.Popen) -> None:
        """arm_clip.py に Ctrl+C を送る。arm_clip.py は来た道を戻り、腕を G1 に返してから終わる"""
        logger.warning("腕の動きを止めます。初期姿勢に戻るのを待ちます")
        try:
            os.killpg(proc.pid, signal.SIGINT)
        except ProcessLookupError:
            return
        try:
            proc.wait(timeout=self.stop_wait_s)
        except KeyboardInterrupt:
            # もう一度 Ctrl+C: こちらは終わるが、arm_clip.py は戻る動きを続ける（別のセッションなので止まらない）
            logger.warning(
                "arm_clip.py は初期姿勢に戻る動きを続けています。リモコンを手元に"
            )
        except subprocess.TimeoutExpired:
            logger.error(
                "arm_clip.py が %g 秒たっても終わらないため、強制終了します。"
                "リモコンで G1 の状態を確かめてください",
                self.stop_wait_s,
            )
            proc.kill()
            proc.wait()

    def describe(self) -> str:
        """登録の一覧（G1 は動かない）"""
        lines = [f"腕の動きの登録（記録の場所: {self.clip_dir}）:"]
        for clip, name in self.clips.items():
            info = json.loads(self.clip_path(name).read_text(encoding="utf-8"))
            when = info.get("edited") or info.get("created", "")
            what = REQUIRED_CLIPS.get(clip, "")
            lines.append(
                f"  {clip}（{what}） ← {name}: 姿勢 {len(info['keys'])} 個、記録 {when}"
            )
        lines.append(
            f"  速さ {self.speed:g}、有線 LAN {self.interface}、配布環境 {self.env_dir}"
        )
        name = next(iter(self.clips.values()))
        lines.append("  再生のコマンド（例）: " + " ".join(self.command(name)))
        lines.append("  記録し直すとき: README の「腕の動きを記録し直す（再学習）」")
        return "\n".join(lines)


def load_settings(config: str | Path) -> dict:
    import yaml

    with open(resolve(config), encoding="utf-8") as f:
        return yaml.safe_load(f)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="腕の動きの登録を確かめる（G1 は動かない）"
    )
    parser.add_argument("--config", default="configs/g1.yaml", help="設定ファイル")
    args = parser.parse_args(argv)
    try:
        player = ArmClipPlayer(**load_settings(args.config)["arm_clip"])
    except ValueError as e:
        print(e)
        return 1
    print(player.describe())
    return 0


if __name__ == "__main__":
    sys.exit(main())

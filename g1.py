"""G1 の道具: G1 とつながっているかを確かめる。配布環境の Python で robot/ のツールを動かす

使い方（Mac、このリポジトリのフォルダで。設定は configs/g1.yaml）:
    pixi run g1 check                          # G1 とつながっているかを順に確かめる（G1 は動かない）
    pixi run g1 arm status                     # robot/arm_clip.py（-i と --clips-dir は自動で付く）
    pixi run g1 arm teach push_right --real    # 腕の動きを記録し直す（motion/clips/ に保存）
    pixi run g1 mode status                    # robot/mode_switch.py（-i は自動で付く）
    pixi run g1 battery                        # robot/safety.py（電池の残量。G1 は動かない）
    pixi run g1 image 画像.jpg [--save 結果.jpg] # 保存した画像で、部品とラベルの認識を試す（G1 は使わない）
    pixi run g1 live                           # ライブ映像で判定し、そろったら「1、緑、一致」と声で知らせる（腕は動かない）
    pixi run g1 roi                            # 印に置いた部品から検査位置を決め、configs/g1.yaml に書く（腕は動かない）
    pixi run g1 --config <設定> check          # 別の設定ファイルを使う（--config はツール名の前に）

robot/ のツールは unitree_sdk2py が要るので、humanoid_hackathon_env の Python で動かす
（configs/g1.yaml の arm_clip.env_dir）。
"""

import argparse
import os
import re
import socket
import subprocess
import sys
from pathlib import Path

from motion.arm_clip_player import (
    ROOT,
    ArmClipPlayer,
    env_python,
    load_settings,
    resolve,
    robot_env,
)

# ツール名 → (robot/ のファイル, 記録の場所を渡すか)
TOOLS = {
    "arm": ("arm_clip.py", True),
    "mode": ("mode_switch.py", False),
    "battery": ("safety.py", False),
}
LOW_BATTERY = 20  # robot/safety.py の BATTERY_MIN と同じ


def tool_command(tool: str, args: list[str], cfg: dict) -> list[str]:
    """robot/ のツールを、配布環境の Python で動かすコマンド"""
    arm = cfg["arm_clip"]
    script, with_clips = TOOLS[tool]
    cmd = [
        str(env_python(arm["env_dir"], arm.get("python"))),
        str(ROOT / "robot" / script),
    ]
    cmd += ["-i", arm.get("interface", "en7")]
    if with_clips:
        cmd += ["--clips-dir", str(resolve(arm.get("clip_dir", "motion/clips")))]
    return cmd + list(args)


def run_tool(tool: str, args: list[str], cfg: dict) -> int:
    cmd = tool_command(tool, args, cfg)
    python = Path(cmd[0])
    if not python.is_file():
        print(f"配布環境の Python がありません: {python}")
        print(
            "configs/g1.yaml の arm_clip.env_dir を確かめ、そのフォルダで pixi install を実行してください"
        )
        return 1
    # このプロセスを置き換える（Ctrl+C や入力が、そのままツールに届く）
    os.execve(str(python), cmd, robot_env(python))
    return 0  # ここには来ない


# ---- 接続の確認（G1 は動かない） ----


class Check:
    def __init__(self):
        self.results: list[tuple[str, bool | None, str]] = []

    def add(self, name: str, ok: bool | None, msg: str) -> None:
        mark = {True: "OK  ", False: "NG  ", None: "注意"}[ok]
        print(f"[{mark}] {name}: {msg}")
        self.results.append((name, ok, msg))

    @property
    def failed(self) -> list[str]:
        return [n for n, ok, _ in self.results if ok is False]


def source_ip(host: str) -> str | None:
    """host へ向かうときに使われる、この Mac の IP（何も送らない）"""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect((host, 9))
            return s.getsockname()[0]
    except OSError:
        return None


def ping(host: str) -> bool:
    wait = ["-t", "2"] if sys.platform == "darwin" else ["-w", "2"]
    try:
        r = subprocess.run(
            ["ping", "-c", "1", *wait, host],
            capture_output=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return r.returncode == 0


def run_robot(tool: str, args: list[str], cfg: dict, timeout: float = 30.0):
    """robot/ のツールを動かして、表示を受け取る。戻り値: (終了コード, 表示)"""
    cmd = tool_command(tool, args, cfg)
    try:
        r = subprocess.run(
            cmd,
            cwd=ROOT,
            env=robot_env(Path(cmd[0])),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return None, f"{timeout:g} 秒たっても終わりませんでした"
    except OSError as e:
        return None, str(e)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def build_perception(cfg: dict):
    """設定どおりの部品認識・ラベル読み取りと、紐づけ定義"""
    import main as app

    label_map = app.load_label_map(app.resolve(cfg["label_map"]))
    detector = app.build_detector(cfg, label_map)
    return detector, app.build_reader(cfg, detector), label_map


def judge(detector, reader, label_map, image):
    """1 枚の画像で判定する。戻り値: (部品, ラベル, 正しいラベル)"""
    part = detector.detect(image)
    label = reader.read(image)
    return part, label, (label_map.get(part) if part is not None else None)


def image_check(paths: list[str], cfg: dict) -> int:
    """保存した画像で、部品とラベルの認識を試す（G1 は使わない）"""
    import cv2
    from verification.verify import verify

    parser = argparse.ArgumentParser(prog="g1 image", description="画像で認識を試す")
    parser.add_argument("images", nargs="+")
    parser.add_argument(
        "--save", help="部品の枠を描いた画像の保存先（画像が 1 枚のとき）"
    )
    args = parser.parse_args(paths)
    try:
        detector, reader, label_map = build_perception(cfg)
    except (ImportError, ValueError, OSError) as e:
        print(e)
        return 1
    for path in args.images:
        image = cv2.imread(path)
        if image is None:
            print(f"{path}: 開けません")
            continue
        part, label, expected = judge(detector, reader, label_map, image)
        verdict = "一致 → 右へ" if verify(part, label, label_map) else "不一致 → 左へ"
        print(
            f"{path}: 部品 {part}、ラベル {label}（正しいラベル {expected}）→ {verdict}"
        )
        box = detector.box_for(image) if hasattr(detector, "box_for") else None
        if args.save:
            if box:
                cv2.rectangle(image, tuple(box[:2]), tuple(box[2:]), (0, 0, 255), 3)
                text = f"part {part} label {label}"
                cv2.putText(
                    image,
                    text,
                    (box[0], max(20, box[1] - 8)),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.8,
                    (0, 0, 255),
                    2,
                )
            cv2.imwrite(args.save, image)
            print(f"枠を描いた画像: {args.save}")
    return 0


def roi_from_box(box, shape, margin: float = 0.5) -> list[float]:
    """部品の枠 [x1, y1, x2, y2] を、幅・高さの margin 倍ずつ広げた検査位置（画像に対する割合）にする"""
    h, w = shape[:2]
    x1, y1, x2, y2 = box
    mx, my = (x2 - x1) * margin, (y2 - y1) * margin
    return [
        round(max(0.0, (x1 - mx) / w), 3),
        round(max(0.0, (y1 - my) / h), 3),
        round(min(1.0, (x2 + mx) / w), 3),
        round(min(1.0, (y2 + my) / h), 3),
    ]


def write_roi(config_path: Path, roi: list[float]) -> None:
    """設定ファイルの inspection_roi の行だけを書き換える（ほかの行とコメントはそのまま）"""
    lines = config_path.read_text(encoding="utf-8").splitlines(keepends=True)
    hits = [i for i, line in enumerate(lines) if line.startswith("inspection_roi:")]
    if len(hits) != 1:
        raise ValueError(f"{config_path} に inspection_roi の行が 1 つではありません（{len(hits)} 個）")
    lines[hits[0]] = f"inspection_roi: [{', '.join(f'{v:g}' for v in roi)}]\n"
    config_path.write_text("".join(lines), encoding="utf-8")


def set_roi(argv: list[str], cfg: dict, config_path: Path) -> int:
    """印に置いた部品を頭部カメラで見つけ、その少し外側までを検査位置にする（G1 は動かない）"""
    import copy

    import cv2

    from camera.unitree_live import DEFAULT_URL, UnitreeLiveCamera

    parser = argparse.ArgumentParser(prog="g1 roi", description="検査位置を決めて書く")
    parser.add_argument("--margin", type=float, default=0.5, help="部品の枠を、幅・高さの何倍ずつ広げるか")
    parser.add_argument("--dry-run", action="store_true", help="書かずに表示だけする")
    args = parser.parse_args(argv)
    whole = copy.deepcopy(cfg)
    whole["inspection_roi"] = None  # 画像全体から探す
    try:
        detector, _, _ = build_perception(whole)
    except (ImportError, ValueError, OSError) as e:
        print(e)
        return 1
    url = cfg.get("unitree_live", {}).get("url", DEFAULT_URL)
    with UnitreeLiveCamera(url, timeout_s=5.0) as cam:
        try:
            image = cam.capture()
        except RuntimeError as e:
            print(e)
            return 1
    part = detector.detect(image)
    box = detector.box_for(image)
    if part is None or box is None:
        print("部品が見つかりません。部品を 1 つだけ印に置き、手を離してからもう一度実行してください")
        return 1
    found = detector._model.predict(image, conf=detector.min_confidence, verbose=False)[0].boxes
    if len(found.cls) > 1:
        print(f"注意: 部品らしいものが {len(found.cls)} 個見えます。いちばん確かなもの（部品 {part}）で決めます")
    roi = roi_from_box(box, image.shape, args.margin)
    h, w = image.shape[:2]
    vis = image.copy()
    cv2.rectangle(vis, tuple(box[:2]), tuple(box[2:]), (0, 200, 0), 2)
    cv2.rectangle(vis, (int(roi[0] * w), int(roi[1] * h)), (int(roi[2] * w), int(roi[3] * h)), (0, 255, 255), 2)
    out = ROOT / "outputs" / "snapshots" / "roi_check.jpg"
    out.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(out), vis)
    print(f"部品 {part} の枠 {box} → 検査位置 inspection_roi: {roi}")
    print(f"確かめる画像（緑が部品、黄色が検査位置）: {out.relative_to(ROOT)}")
    if args.dry_run:
        return 0
    write_roi(config_path, roi)
    print(f"{config_path.relative_to(ROOT) if config_path.is_relative_to(ROOT) else config_path} に書きました")
    return 0


def check(cfg: dict) -> int:
    arm = cfg["arm_clip"]
    conn = cfg.get("connection", {})
    pc1, pc2 = conn.get("pc1", "192.168.123.161"), conn.get("pc2", "192.168.123.164")
    c = Check()
    print("G1 とつながっているかを確かめます（G1 は動きません）\n")

    # 1. 配布環境
    python = env_python(arm["env_dir"], arm.get("python"))
    c.add(
        "配布環境の Python",
        python.is_file(),
        str(python)
        if python.is_file()
        else f"{python} がありません（env_dir で pixi install）",
    )

    # 2. 有線 LAN
    iface = arm.get("interface", "en7")
    try:
        socket.if_nametoindex(iface)
        has_iface = True
    except OSError:
        has_iface = False
    ip = source_ip(pc1)
    if not has_iface:
        c.add(
            "有線 LAN",
            False,
            f"{iface} が見つかりません（ifconfig で名前を確かめ、configs/g1.yaml の interface を直す）",
        )
    elif not ip or not ip.startswith("192.168.123."):
        c.add(
            "有線 LAN",
            False,
            f"この Mac の IP が 192.168.123.x ではありません（今: {ip}）。{iface} を 192.168.123.99 にする",
        )
    else:
        c.add("有線 LAN", True, f"{iface}、この Mac の IP {ip}")

    # 3. G1 の中の PC
    for name, host in (("PC1（動きの制御）", pc1), ("PC2（カメラ）", pc2)):
        ok = ping(host)
        c.add(
            name,
            ok,
            f"{host} に届きます"
            if ok
            else f"{host} に届きません（LAN ケーブルと G1 の電源を確かめる）",
        )

    # 4. 頭部カメラ
    image = None
    if cfg.get("camera") == "unitree_live":
        from camera.unitree_live import UnitreeLiveCamera, save_snapshot

        live = cfg.get("unitree_live", {})
        with UnitreeLiveCamera(
            live.get("url", f"http://{pc2}:8080/stream"), timeout_s=5.0
        ) as cam:
            try:
                image = cam.capture()
                h, w = image.shape[:2]
                path = save_snapshot(image, ROOT / "outputs" / "snapshots")
                c.add(
                    "頭部カメラ", True, f"幅 {w} x 高さ {h} → {path.relative_to(ROOT)}"
                )
            except RuntimeError as e:
                c.add("頭部カメラ", False, str(e))

    # 5. G1 の状態（DDS）と電池
    if python.is_file():
        code, out = run_robot("arm", ["status"], cfg)
        m = re.search(r"電池:\s*(\d+)%", out)
        if code == 0 and m:
            soc = int(m.group(1))
            c.add(
                "G1 の状態と電池",
                soc > LOW_BATTERY,
                f"関節の状態が届きます。電池 {soc}%",
            )
        elif code == 0:
            c.add(
                "G1 の状態と電池",
                None,
                "関節の状態は届きますが、電池の残量を読めません（pixi run g1 battery）",
            )
        else:
            last = out.strip().splitlines()[-1] if out.strip() else ""
            c.add("G1 の状態と電池", False, f"G1 とつながりません: {last}")

        code, out = run_robot("mode", ["status", "--voice", "none"], cfg)
        m = re.search(r"今の状態の番号:\s*(\d+)", out)
        if m:
            fsm = int(m.group(1))
            if fsm in (0, 1):
                name = "ゼロトルク" if fsm == 0 else "ダンピング"
                c.add(
                    "G1 のモード",
                    False,
                    f"{name}（{fsm}）です。コントローラーでレギュラーモードにする",
                )
            else:
                c.add(
                    "G1 のモード",
                    True,
                    f"状態の番号 {fsm}（ゼロトルク・ダンピングではない）",
                )
        else:
            c.add(
                "G1 のモード", None, "状態の番号を読めません（pixi run g1 mode status）"
            )

    # 6. 腕の動きの登録
    try:
        player = ArmClipPlayer(**arm)
        names = "、".join(f"{k} ← {v}" for k, v in player.clips.items())
        c.add("腕の動きの登録", True, names)
    except ValueError as e:
        c.add("腕の動きの登録", False, str(e).replace("\n", " "))

    # 7. 画像認識（カメラの 1 枚で試す）
    try:
        detector, reader, label_map = build_perception(cfg)
        if image is not None and cfg.get("part_detector") != "mock":
            part, label, expected = judge(detector, reader, label_map, image)
            c.add(
                "画像認識",
                None if part is None or label is None else True,
                f"部品 {part}、ラベル {label}（正しいラベル {expected}）",
            )
        else:
            c.add(
                "画像認識",
                True,
                f"部品認識 {cfg['part_detector']}、ラベル読み取り {cfg['label_reader']}",
            )
    except (ImportError, ValueError, OSError) as e:
        c.add("画像認識", False, str(e))

    print()
    if c.failed:
        print(
            "NG の項目を直してから、もう一度 pixi run g1 check を実行してください: "
            + "、".join(c.failed)
        )
        return 1
    print(
        "つながっています。実機で動かすときは: pixi run python main.py --config configs/g1.yaml --real"
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="G1 の接続の確認と、robot/ のツール")
    parser.add_argument(
        "--config", default="configs/g1.yaml", help="設定ファイル（ツール名の前に書く）"
    )
    parser.add_argument(
        "tool",
        choices=["check", "image", "live", "roi", *TOOLS],
        help="check / image / live / roi / arm / mode / battery",
    )
    parser.add_argument("args", nargs=argparse.REMAINDER, help="ツールに渡すもの")
    args = parser.parse_args(argv)
    cfg = load_settings(args.config)
    if args.tool == "check":
        return check(cfg)
    if args.tool == "image":
        return image_check(args.args, cfg)
    if args.tool == "live":
        from camera.live_judge import main as live_main

        return live_main(args.args, cfg)
    if args.tool == "roi":
        return set_roi(args.args, cfg, resolve(args.config))
    return run_tool(args.tool, args.args, cfg)


if __name__ == "__main__":
    sys.exit(main())

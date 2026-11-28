"""足を固定したまま（脚には命令を送らない）、両腕だけを動かす。「手で教えて、再生する」テレオペの代わり。

仕組み: rt/arm_sdk に、腕の関節の目標角度を送る。脚はG1の歩行制御が支えたまま（レギュラーモード）。
  Unitree公式 Python SDK の high_level の例（g1_arm7_sdk_dds_example）と同じ使い方。
  送る関節: 腰 12〜14（始めの角度で保持するだけ）、左腕 15〜21、右腕 22〜28。脚 0〜11 には一切送らない。
  g1-label-handover の方針（動作はテレオペの記録を再生、ラベルと部品は決まった位置）に合わせ、
  決まった位置ごとに動き（クリップ）を教えて保存し、番号に応じて再生する。

このファイルは humanoid_hackathon_env の Python（unitree_sdk2py が入っている）で動かす。
g1-label-handover では pixi run g1 arm … で動かす。-i（configs/g1.yaml の interface）と
--clips-dir motion/clips は自動で付くので、記録は motion/clips/ に読み書きされる。

使い方（Mac、g1-label-handover のフォルダで。G1はレギュラーモードで立っていること。スタッフ立会い）:
  pixi run g1 arm status                          # 今の腕の角度と電池を表示（動かない）
  pixi run g1 arm test --real                     # 両ひじを15度曲げて戻し、角度を数字で表示
  pixi run g1 arm teach push_right --real         # 手で腕を動かして、動きを記録する
  pixi run g1 arm play push_right --real --speed 0.5   # 記録した動きを再生（最初は遅く）
  pixi run g1 arm list                            # 記録した動きの一覧
  pixi run g1 arm reset --real                    # 腕の姿勢をリセット（G1のふだんの姿勢に戻す）
  pixi run g1 arm backup                          # 記録した動きを全部、バックアップに残す
  pixi run g1 arm show push_right                 # 記録した姿勢の角度を表示（動かない）
  pixi run g1 arm edit push_right --real          # 記録を1つずつ動かして確かめ、角度を数字で直す
  （humanoid_hackathon_env/scripts/ に置いて pixi run python scripts/arm_clip.py -i en7 … でも動く）
  再生（play）と編集（edit）は、必ず「記録したときの初期姿勢」に腕を移してから動き始め、最後も初期姿勢に戻す
  上書きして保存するときは、前の記録を（記録の場所）/backup/ に自動で残す
  --real を付けないときは、G1に命令を送らず、計画だけを表示する（ドライラン）

教えるとき（teach）のコマンド（文字を打って Enter）:
  f = 両腕の力を抜く（先に腕を手で支えること）  fl / fr = 左腕だけ / 右腕だけ力を抜く
  h = 今の位置で両腕を止める（重さで少し下がるので、止まった位置を見て確かめる）
  s = 今の止めた姿勢を記録する   u = 最後の記録を消す   q = 始めの姿勢に戻って保存・終了
  最後の記録は、机から離れた（上に持ち上げた）姿勢にする。そこから始めの姿勢へ戻るため

安全の決まり（強制）:
  - 脚には命令を送らない。腰は始めの角度で保持するだけ
  - 腕の速さは最大 --max-speed（初期 0.4 rad/秒、上限 1.0）。関節は可動範囲の内側に収める
  - 腕の硬さ（kp）は控えめ（初期 50）。当たっても強く押し続けない
  - 当たったら止める: 目標と実際の角度の差が --collision（0.35 rad）を超えたら止め、来た道をゆっくり戻る
  - 電池が20%以下・Ctrl+C: 動きを止め、ゆっくり始めの姿勢に戻ってから、腕をG1の制御に返す
  - 腕を返すときは、0〜1の重みをゆっくり下げる（急に腕が動かないように）
"""
import argparse
import json
import math
import re
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
CLIPS = HERE / "data" / "clips"
DT = 0.02                                  # 50Hz で送り続ける
WAIST = [12, 13, 14]
ARMS = list(range(15, 29))                 # 左 15〜21、右 22〜28
LEFT, RIGHT = ARMS[:7], ARMS[7:]
WEIGHT = 29                                # arm_sdk の重み（0=G1の制御、1=このツールの目標）
NAMES = ["肩・前後", "肩・左右", "肩・ひねり", "ひじ", "手首・ひねり", "手首・上下", "手首・左右"]
_LIM = [(-3.0892, 2.6704), (-1.5882, 2.2515), (-2.618, 2.618), (-1.0472, 2.0944),
        (-1.9722, 1.9722), (-1.6144, 1.6144), (-1.6144, 1.6144)]
LIMITS = {j: _LIM[i] for i, j in enumerate(LEFT)}
LIMITS.update({j: ((-_LIM[i][1], -_LIM[i][0]) if i == 1 else _LIM[i]) for i, j in enumerate(RIGHT)})  # 右肩の左右は逆
MARGIN = 0.1


EDIT_HELP = """編集のコマンド（文字を打って Enter）:
  n または Enter = 次の姿勢へ動く   p = 前の姿勢へ戻る   g 番号 = その姿勢へ（g 0 は初期姿勢）
  lel +5 = 左ひじを +5度 動かす（l=左 r=右 / sp=肩・前後 sr=肩・左右 sy=肩・ひねり el=ひじ
           wr=手首・ひねり wp=手首・上下 wy=手首・左右。1回に15度まで）
  fl / fr / h = 手で動かして直す（teach と同じ。体を押さないよう、数字で直すほうがおすすめ）
  r = 今の姿勢で、この姿勢を置き換える   i = 今の姿勢を、この姿勢のうしろに足す   d = この姿勢を消す
  show = 姿勢の一覧   w = 保存（前の記録はバックアップに残す）   q = 終わる（初期姿勢へ戻って腕を返す）"""


class Abort(Exception):
    pass


class Collision(Exception):
    pass


def clamp(j, q):
    lo, hi = LIMITS[j]
    return min(max(q, lo + MARGIN), hi - MARGIN)


class Arms:
    """腕の目標を 50Hz で送り続ける。脚（0〜11）には何も入れない"""

    def __init__(self, real, kp, kd, kd_free):
        self.real, self.kp, self.kd, self.kd_free = real, kp, kd, kd_free
        self.state = None
        self.weight = 0.0
        self.target = {}                   # 関節番号 → 目標角度
        self.free = set()                  # 力を抜いている腕の関節
        self.lock = threading.Lock()
        if real:
            from unitree_sdk2py.core.channel import ChannelPublisher, ChannelSubscriber
            from unitree_sdk2py.idl.default import unitree_hg_msg_dds__LowCmd_
            from unitree_sdk2py.idl.unitree_hg.msg.dds_ import LowCmd_, LowState_
            from unitree_sdk2py.utils.crc import CRC
            self.cmd, self.crc = unitree_hg_msg_dds__LowCmd_(), CRC()
            self.pub = ChannelPublisher("rt/arm_sdk", LowCmd_)
            self.pub.Init()
            self.sub = ChannelSubscriber("rt/lowstate", LowState_)
            self.sub.Init(self._on_state, 10)
        else:
            self.sim = {j: 0.0 for j in WAIST + ARMS}    # ドライラン：目標どおりに動いたことにする
        self.alive = True
        threading.Thread(target=self._loop, daemon=True).start()

    def _on_state(self, msg):
        self.state = msg

    def measured(self, j):
        if not self.real:
            return self.sim[j]
        return float(self.state.motor_state[j].q)

    def wait_state(self, timeout=5.0):
        t0 = time.time()
        while self.real and self.state is None:
            if time.time() - t0 > timeout:
                raise SystemExit("G1の関節の状態（rt/lowstate）が届きません。接続を確かめてください。")
            time.sleep(0.05)

    def _loop(self):
        while self.alive:
            t0 = time.time()
            with self.lock:
                if self.real and self.target:
                    m = self.cmd.motor_cmd
                    m[WEIGHT].q = self.weight
                    for j, q in self.target.items():
                        free = j in self.free
                        m[j].q, m[j].dq, m[j].tau = (self.measured(j) if free else q), 0.0, 0.0
                        m[j].kp = 0.0 if free else (60.0 if j in WAIST else self.kp)
                        m[j].kd = self.kd_free if free else self.kd
                    self.cmd.crc = self.crc.Crc(self.cmd)
                    self.pub.Write(self.cmd)
                elif not self.real:
                    self.sim.update(self.target)
            time.sleep(max(0.0, DT - (time.time() - t0)))

    def pose(self):
        return [self.measured(j) for j in ARMS]


def describe(q):
    return "  ".join(f"{'左' if i < 7 else '右'}{NAMES[i % 7]} {math.degrees(v):+5.0f}°" for i, v in enumerate(q))


def describe_arm(q, side="l"):
    """片腕だけを短く表示する（side: l=左、r=右）"""
    o = 0 if side == "l" else 7
    return ("左腕: " if side == "l" else "右腕: ") + "  ".join(
        f"{NAMES[i]} {math.degrees(q[o + i]):+4.0f}°" for i in range(7))


JOG = {"sp": 0, "sr": 1, "sy": 2, "el": 3, "wr": 4, "wp": 5, "wy": 6}   # 編集で使う関節の略号


def save_clip(name, clip):
    """動きを保存する。同じ名前の記録があれば、先に data/clips/backup/ へ残す"""
    CLIPS.mkdir(parents=True, exist_ok=True)
    path = CLIPS / f"{name}.json"
    if path.exists():
        bdir = CLIPS / "backup"
        bdir.mkdir(exist_ok=True)
        bak = bdir / f"{name}_{time.strftime('%Y%m%d-%H%M%S')}.json"
        bak.write_text(path.read_text())
        print(f"前の記録をバックアップに残しました: {bak}")
    path.write_text(json.dumps(clip, ensure_ascii=False, indent=1))
    print(f"保存しました: {path}（姿勢 {len(clip['keys'])} 個）")


def main():
    ap = argparse.ArgumentParser(description="脚は動かさず、両腕だけを、手で教えて再生する")
    ap.add_argument("cmd", choices=["status", "test", "teach", "play", "edit", "show", "list", "backup", "reset"])
    ap.add_argument("names", nargs="*", help="動きの名前（teach は1つ、play は続けて複数）")
    ap.add_argument("-i", "--interface", help="有線LANアダプタの名前（例: en7）")
    ap.add_argument("--real", action="store_true", help="実機に命令を送る（付けなければドライラン）")
    ap.add_argument("--speed", type=float, default=1.0, help="再生の速さの倍率（最初は 0.5）")
    ap.add_argument("--max-speed", type=float, default=0.4, help="腕の関節の最大の速さ（rad/秒、上限1.0）")
    ap.add_argument("--kp", type=float, default=None,
                    help="腕の硬さ（初期50、上限80）。play では、教えたときの硬さを使う（重さで下がる量を、教えたときとそろえるため）")
    ap.add_argument("--kd", type=float, default=1.5)
    ap.add_argument("--kd-free", type=float, default=2.0, help="力を抜いたときの、動きのにぶさ")
    ap.add_argument("--collision", type=float, default=0.35, help="目標と実際の差がこれを超えたら、当たったとみなす（rad）")
    ap.add_argument("--voice", choices=["mac", "g1", "both", "none"], default="both")
    ap.add_argument("--test-angle", type=float, default=15, help="test で、ひじを曲げる角度（度、上限20）")
    ap.add_argument("--yes", action="store_true", help="確認済み（judge_push.py から呼ぶとき。始めに確認を済ませてある）")
    ap.add_argument("--quiet", action="store_true", help="「腕を動かします」「動作が終わりました」を話さない")
    ap.add_argument("--clips-dir", help="記録の場所（省略時は、このファイルの隣の data/clips）")
    a = ap.parse_args()
    a.max_speed = min(a.max_speed, 1.0)
    global CLIPS
    if a.clips_dir:
        CLIPS = Path(a.clips_dir).expanduser().resolve()

    if a.cmd == "list":
        for p in sorted(CLIPS.glob("*.json")):
            c = json.loads(p.read_text())
            print(f"{p.stem}: 姿勢 {len(c['keys'])} 個（{c.get('created', '')}" + (f"、直した日時 {c['edited']}" if c.get("edited") else "") + "）")
        return
    if a.cmd == "backup":
        files = sorted(CLIPS.glob("*.json"))
        if not files:
            raise SystemExit("記録した動きがありません")
        bdir = CLIPS / "backup" / time.strftime("%Y%m%d-%H%M%S")
        bdir.mkdir(parents=True)
        for p in files:
            (bdir / p.name).write_text(p.read_text())
        print(f"{len(files)} 個の動きを、バックアップに残しました: {bdir}")
        return
    if a.cmd in ("show", "edit") and len(a.names) != 1:
        raise SystemExit(f"{a.cmd} には、動きの名前を1つ指定してください（例: {a.cmd} push_right）")
    if a.cmd == "teach" and len(a.names) != 1:
        raise SystemExit("teach には、動きの名前を1つ指定してください（例: teach pick_1）")
    if a.cmd == "play" and not a.names:
        raise SystemExit("play には、動きの名前を指定してください（例: play pick_1）")
    clips = []
    for n in a.names if a.cmd in ("play", "show", "edit") else []:
        p = CLIPS / f"{n}.json"
        if not p.exists():
            raise SystemExit(f"動き {n} がありません（{p}）。先に teach で記録してください。")
        clips.append((n, json.loads(p.read_text())))
    if a.cmd == "show":
        name, clip = clips[0]
        print(f"{name}: 姿勢 {len(clip['keys'])} 個、腕の硬さ kp {clip.get('kp', 50)}")
        print(f"  初期姿勢  {describe_arm(clip['home'], 'l')}")
        print(f"            {describe_arm(clip['home'], 'r')}")
        for k, q in enumerate(clip["keys"], 1):
            moved_r = max(abs(x - y) for x, y in zip(q[7:], clip["home"][7:])) > 0.05
            print(f"  姿勢 {k:2d}  {describe_arm(q, 'l')}" + ("   ※右腕も動いています" if moved_r else ""))
        return
    if a.kp is None:                               # 指定が無ければ、教えたときの硬さ（無ければ50）
        a.kp = float(clips[0][1].get("kp", 50.0)) if clips else 50.0
    a.kp = min(a.kp, 80.0)
    if a.cmd in ("play", "edit"):
        print(f"腕の硬さ kp = {a.kp:.0f}（教えたときと同じにすると、重さで下がる量がそろう）")

    # status は読むだけ（目標を1つも入れないので、腕の命令は送られない）。いつも実機につなぐ
    connect = a.real or a.cmd == "status"
    if connect and not a.interface:
        raise SystemExit("実機につなぐには -i <有線LANアダプタの名前> が必要です（例: -i en7）")
    from robot_actions import Robot
    robot = Robot(interface=a.interface, dry_run=not connect, voice=a.voice, arm=(a.cmd == "reset" and connect))
    arms = Arms(real=connect, kp=a.kp, kd=a.kd, kd_free=a.kd_free)
    if not connect and clips:                      # ドライラン：記録したときの始めの姿勢から始めたことにする
        arms.sim.update(dict(zip(ARMS, clips[0][1]["home"])))

    if a.cmd == "status":
        arms.wait_state()
        print("腕:", describe(arms.pose()))
        print("腰:", "  ".join(f"{j}:{math.degrees(arms.measured(j)):+.0f}°" for j in WAIST))
        soc = robot.battery_soc()
        print("電池:", "読めません" if soc is None else f"{soc}%")
        return

    if a.cmd == "reset":
        # 腕の姿勢のリセット：①このツールが腕を持ったままなら、今の位置からゆっくりG1の制御に返す
        #                      ②決まった動作（右手を上げるなど）で止まっていれば、release arm で戻す
        if a.real and not a.yes:
            print("腕を、G1のふだんの姿勢に戻します（脚には命令を送りません）。腕のまわりに人や物がないことを確かめてください。")
            if input("確かめたら yes と入力してください: ").strip().lower() != "yes":
                raise SystemExit("中止しました（腕は動いていません）")
        arms.wait_state()
        with arms.lock:
            arms.target = {j: arms.measured(j) for j in WAIST + ARMS}   # 今の位置のまま持つ（急に動かない）
            arms.weight = 1.0
        time.sleep(0.3)
        t0 = time.time()
        while time.time() - t0 < 2.5:                                 # 重みをゆっくり 0 にして、G1の制御に返す
            arms.weight = max(0.0, 1.0 - (time.time() - t0) / 2.5)
            time.sleep(DT)
        arms.weight = 0.0
        time.sleep(0.3)
        arms.alive = False
        print("腕をG1の制御に返しました")
        robot.arm_release()                                           # 決まった動作の姿勢も戻す
        time.sleep(2.0 if a.real else 0.0)
        print("release arm を送りました。腕はふだんの姿勢に戻っています")
        return 0

    # ---- ここから腕を動かす ----
    if a.real:
        from mode_switch import get_fsm_id
        from unitree_sdk2py.g1.loco.g1_loco_client import LocoClient
        loco = LocoClient()
        loco.SetTimeout(5.0)
        loco.Init()
        fsm = get_fsm_id(loco)
        if fsm in (0, 1):
            raise SystemExit("ゼロトルクかダンピングの状態です。レギュラーモードで立たせてから実行してください。")
        soc = robot.battery_soc()
        if soc is not None and soc <= robot.battery_min:
            raise SystemExit(f"電池の残量が {soc}% です。腕は動かしません。")
        print("両腕を動かします（脚には命令を送りません）。次を確かめてください:")
        for c in ["スタッフが立ち会い、リモコンですぐに止められる", "腕の届く範囲に、人の顔や体がない",
                  "机と腕の間に、すき間がある（始めの姿勢で机に触れていない）"]:
            print("  -", c)
        if not a.yes and input("すべて確かめたら yes と入力してください: ").strip().lower() != "yes":
            raise SystemExit("中止しました（腕は動いていません）")
    arms.wait_state()

    home = arms.pose()
    waist = {j: arms.measured(j) for j in WAIST}
    with arms.lock:
        arms.target = {**waist, **dict(zip(ARMS, home))}
    visited = []                                   # 通った姿勢（当たったときに戻る道）
    speed = max(0.05, a.max_speed * a.speed)

    def check():
        if robot.halted:
            raise Abort("電池の残量が少ない")

    def ramp_weight(to, sec):
        w0, t0 = arms.weight, time.time()
        while True:
            r = min(1.0, (time.time() - t0) / sec)
            arms.weight = w0 + (to - w0) * r
            if r >= 1.0:
                return
            time.sleep(DT)

    def move(q_to, spd, watch=True):
        """今の目標から q_to まで、なめらかに動かす（速さ spd rad/秒以下）"""
        q_to = [clamp(j, q) for j, q in zip(ARMS, q_to)]
        q_from = [arms.target[j] for j in ARMS]
        dur = max(0.6, max(abs(b - c) for b, c in zip(q_to, q_from)) / spd)
        t0 = time.time()
        while True:
            if watch:
                check()
            r = min(1.0, (time.time() - t0) / dur)
            s = 0.5 - 0.5 * math.cos(math.pi * r)
            with arms.lock:
                for j, b, c in zip(ARMS, q_from, q_to):
                    arms.target[j] = b + (c - b) * s
            if watch and a.real:
                err = max(abs(arms.target[j] - arms.measured(j)) for j in ARMS if j not in arms.free)
                if err > a.collision:
                    with arms.lock:                # 押し続けないように、今の位置で止める
                        for j in ARMS:
                            arms.target[j] = arms.measured(j)
                    raise Collision(f"目標との差 {err:.2f} rad")
            if r >= 1.0:
                return
            time.sleep(DT)

    def go_home(reason):
        """来た道を逆に、ゆっくり始めの姿勢へ戻る"""
        print(f"{reason}。来た道をゆっくり戻ります。")
        for q in reversed(visited):
            try:
                move(q, speed * 0.5, watch=False)
            except Exception:
                break
        move(home, speed * 0.5, watch=False)

    def release():
        ramp_weight(0.0, 2.0)                      # 腕をG1の制御に、ゆっくり返す
        time.sleep(0.3)
        arms.alive = False

    ramp_weight(1.0, 1.5)                          # 今の姿勢のまま、このツールの目標に切り替える
    if not a.quiet:
        robot.announce("腕を動かします。", "Moving my arms.", (0, 200, 255))
    result = 0                                     # 終了コード: 0=成功 2=当たって戻った 3=止めた
    try:
        if a.cmd == "test":
            deg = min(abs(a.test_angle), 20.0)
            elbows = {18: "左ひじ", 25: "右ひじ"}

            def report(when):
                for j, name in elbows.items():
                    h = home[ARMS.index(j)]
                    print(f"  {when} {name}: 目標 {math.degrees(arms.target[j] - h):+5.1f}°  "
                          f"実際 {math.degrees(arms.measured(j) - h):+5.1f}°（始めの角度からの変化）")

            q = list(home)
            for j in elbows:                       # 両ひじを --test-angle 度だけ曲げる
                q[ARMS.index(j)] += math.radians(deg)
            print(f"両ひじを {deg:.0f}度 曲げます")
            move(q, speed)
            visited.append(q)
            time.sleep(2.0)
            report("曲げたとき")
            print("始めの角度に戻します")
            move(home, speed)
            visited.clear()
            time.sleep(1.5)
            report("戻したとき")
            print("戻しました。腕の動きの通り道は使えています。")

        elif a.cmd == "teach":
            keys = []
            print(__doc__.split("教えるとき（teach）のコマンド")[1].split("安全の決まり")[0])
            while True:
                check()
                c = input(f"[記録 {len(keys)} 個] コマンド（f/fl/fr/h/s/u/q）: ").strip().lower()
                if robot.halted:
                    raise Abort("電池の残量が少ない")
                if c in ("f", "fl", "fr"):
                    js = set(LEFT if c == "fl" else RIGHT if c == "fr" else ARMS)
                    with arms.lock:
                        arms.free |= js
                    print("力を抜きました。腕を支えながら動かしてください。終わったら h で止めます。")
                elif c == "h":
                    with arms.lock:
                        for j in ARMS:
                            arms.target[j] = clamp(j, arms.measured(j))
                        arms.free.clear()
                    print("止めました。止まった位置を確かめて、良ければ s で記録します。")
                elif c == "s":
                    if arms.free:
                        print("先に h で止めてください。")
                        continue
                    q = [arms.target[j] for j in ARMS]
                    keys.append(q)
                    visited.append(q)
                    print(f"記録 {len(keys)}:", describe(q))
                elif c == "u" and keys:
                    keys.pop()
                    visited.pop()
                    print("最後の記録を消しました")
                elif c == "q":
                    if arms.free:
                        print("先に h で止めてください。")
                        continue
                    break
            if keys:
                save_clip(a.names[0], {"name": a.names[0], "created": time.strftime("%Y-%m-%d %H:%M"),
                                       "home": home, "keys": keys, "kp": a.kp})
            go_home("記録を終わります")
            visited.clear()

        elif a.cmd == "play":
            start = clips[0][1]["home"]
            far = max(abs(x - y) for x, y in zip(home, start))
            print(f"記録したときの初期姿勢へ、ゆっくり移ります（今の姿勢との差 {math.degrees(far):.0f}°）")
            move(start, speed * 0.5)               # 腕だけを、記録したときの初期姿勢にそろえてから動かす
            visited.append(start)
            time.sleep(0.5)
            for name, clip in clips:
                print(f"再生: {name}（姿勢 {len(clip['keys'])} 個、速さ {speed:.2f} rad/秒）")
                for k, q in enumerate(clip["keys"], 1):
                    if not a.real:
                        print(f"  [計画] 姿勢 {k}:", describe(q))
                    move(q, speed)
                    visited.append(q)
            move(start, speed)                     # 最後の姿勢（机から離れた所）から、初期姿勢へ
            visited.clear()
            if not a.quiet:
                robot.announce("動作が終わりました。", "Motion finished.", (0, 255, 0))

        else:                                      # edit：記録を1つずつ動かして確かめ、直す
            name, clip = clips[0]
            keys = [list(q) for q in clip["keys"]]
            start = clip["home"]
            print("記録したときの初期姿勢へ、ゆっくり移ります")
            move(start, speed * 0.5)
            visited.append(start)
            slow = speed * 0.6
            idx, changed = 0, False                # idx: 0=初期姿勢、k=姿勢k
            print(EDIT_HELP)

            def go(k):
                nonlocal idx
                move(start if k == 0 else keys[k - 1], slow)
                idx = k
                visited[:] = [start] + keys[:idx]
                print(f"→ {'初期姿勢' if k == 0 else f'姿勢 {k}/{len(keys)}'}  {describe_arm([arms.target[j] for j in ARMS], 'l')}")

            while True:
                check()
                c = input(f"[{'初期姿勢' if idx == 0 else f'姿勢 {idx}/{len(keys)}'}{'・未保存の変更あり' if changed else ''}] コマンド: ").strip().lower()
                if robot.halted:
                    raise Abort("電池の残量が少ない")
                try:
                    m = re.fullmatch(r"([lr])(sp|sr|sy|el|wr|wp|wy)\s*([+-]?\d+(?:\.\d+)?)", c)
                    if c in ("n", ""):
                        if idx < len(keys):
                            go(idx + 1)
                        else:
                            print("最後の姿勢です")
                    elif c == "p":
                        go(max(0, idx - 1))
                    elif c.startswith("g "):
                        k = int(c.split()[1])
                        if 0 <= k <= len(keys):
                            go(k)
                    elif m:                        # 関節を数字で少し動かす（体を押さないので、体が揺れにくい）
                        if arms.free:
                            print("先に h で止めてください。")
                            continue
                        deg = max(-15.0, min(15.0, float(m.group(3))))
                        q = [arms.target[j] for j in ARMS]
                        q[(0 if m.group(1) == "l" else 7) + JOG[m.group(2)]] += math.radians(deg)
                        move(q, slow * 0.5)
                        print(f"   {describe_arm([arms.target[j] for j in ARMS], m.group(1))}")
                    elif c in ("fl", "fr", "f"):
                        with arms.lock:
                            arms.free |= set(LEFT if c == "fl" else RIGHT if c == "fr" else ARMS)
                        print("力を抜きました。腕を支えながら動かしてください。終わったら h で止めます。")
                    elif c == "h":
                        with arms.lock:
                            for j in ARMS:
                                arms.target[j] = clamp(j, arms.measured(j))
                            arms.free.clear()
                        print("止めました")
                    elif c in ("r", "i") and arms.free:
                        print("先に h で止めてください。")
                    elif c == "r":
                        if idx == 0:
                            print("初期姿勢は置き換えられません（i で、姿勢1の前に足せます）")
                        else:
                            keys[idx - 1] = [arms.target[j] for j in ARMS]
                            changed = True
                            print(f"姿勢 {idx} を、今の姿勢で置き換えました")
                    elif c == "i":
                        keys.insert(idx, [arms.target[j] for j in ARMS])
                        idx += 1
                        visited[:] = [start] + keys[:idx]
                        changed = True
                        print(f"今の姿勢を、姿勢 {idx} として足しました（全部で {len(keys)} 個）")
                    elif c == "d":
                        if idx == 0:
                            print("初期姿勢は消せません")
                        else:
                            del keys[idx - 1]
                            changed = True
                            print(f"姿勢 {idx} を消しました（全部で {len(keys)} 個）")
                            go(idx - 1)
                    elif c == "show":
                        for k, q in enumerate(keys, 1):
                            print(f"  {'→' if k == idx else ' '} 姿勢 {k:2d}  {describe_arm(q, 'l')}")
                    elif c == "w":
                        save_clip(name, {**clip, "keys": keys, "edited": time.strftime("%Y-%m-%d %H:%M"),
                                         "kp": clip.get("kp", a.kp)})
                        changed = False
                    elif c == "q":
                        if arms.free:
                            print("先に h で止めてください。")
                            continue
                        if changed and input("保存していない変更があります。保存しますか（y/n）: ").strip().lower() == "y":
                            save_clip(name, {**clip, "keys": keys, "edited": time.strftime("%Y-%m-%d %H:%M"),
                                             "kp": clip.get("kp", a.kp)})
                        break
                    else:
                        print(EDIT_HELP)
                except Collision as e:              # 編集中に当たったら、その場で止めて、続けられるようにする
                    robot.announce("腕が何かに当たりました。止めました。", "Contact detected. Stopped.", (255, 0, 0))
                    print(f"当たりを検知して止めました（{e}）。p で前の姿勢に戻れます。")
            go_home("編集を終わります")
            visited.clear()
    except Collision as e:
        result = 2
        robot.wait()
        robot.announce("腕が何かに当たりました。止めて、戻ります。", "Contact detected. Stopping and going back.",
                       (255, 0, 0))
        time.sleep(1.0)
        go_home(f"当たりを検知しました（{e}）")
    except Abort as e:
        result = 3
        go_home(f"止めます（{e}）")
    except KeyboardInterrupt:
        result = 3
        go_home("Ctrl+C で止めます")
    finally:
        release()
        robot.wait()
        print("腕をG1の制御に返しました。")
        if a.cmd == "test" and a.real:
            time.sleep(1.0)
            for j, name in ((18, "左ひじ"), (25, "右ひじ")):
                print(f"  返したあと {name}: 始めの角度からの変化 "
                      f"{math.degrees(arms.measured(j) - home[ARMS.index(j)]):+5.1f}°")
    return result


if __name__ == "__main__":
    raise SystemExit(main())

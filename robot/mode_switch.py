"""G1のモードを切り替えて、終わったら声で知らせる。

    status  : 今の状態の番号と、SDKの関数が送る番号を表示する（G1は動かない）
    damp    : ダンピングモードにする（SDKの Damp()）→「ダンピングモード完了」
    regular : レギュラーモードにする（SDKの Start()）→「レギュラーモード完了」
              --manual を付けると命令は送らず、コントローラーでの切り替えを待って知らせる

完了の声は、G1の状態の番号が変わったことを確かめてから出す。
番号を読めないときは、人が目で確かめて y を入力したときだけ出す。

実行の前に:
    - スタッフが立ち会っていること。初めて使うときは、何をするかをスタッフに伝える
    - damp   : 立っているG1は倒れる。G1が吊り具に吊られているか、床に座って/寝ていること
    - regular: G1が吊り具に吊られ、両足が床に着いていること。周り2m以内に人がいないこと
      ※技術資料では「歩ける状態への切り替えはコントローラーで行う」となっている。
        SDKで切り替えるのは、スタッフの許可を得たときだけ。許可が無ければ --manual を使う

使い方（Mac、g1-label-handover のフォルダで。-i は configs/g1.yaml から自動で付く）:
    pixi run g1 mode status
    pixi run g1 mode damp
    pixi run g1 mode regular --manual
（humanoid_hackathon_env/scripts/ に置いたとき）:
    pixi run python scripts/mode_switch.py -i en7 status
    pixi run python scripts/mode_switch.py -i en7 damp
    pixi run python scripts/mode_switch.py -i en7 regular
    pixi run python scripts/mode_switch.py -i en7 regular --manual
    （--voice mac|g1|both|none で声の出し先、--dry-run でG1に命令を送らず流れだけ確かめる）
"""
import argparse
import inspect
import json
import re
import subprocess
import sys
import time
from pathlib import Path

VOICE = {  # 日本語はMacの声、英語はG1の声（G1の声は英語と中国語だけ）
    "damp": ("ダンピングモード完了", "Damping mode complete."),
    "regular": ("レギュラーモード完了", "Regular mode complete."),
}
LABEL = {"damp": "ダンピングモード", "regular": "レギュラーモード"}
CHECKS = {
    "damp": [
        "スタッフが立ち会っている",
        "G1は吊り具に吊られている、または床に座って/寝ている（立っているG1は倒れます）",
    ],
    "regular": [
        "スタッフの許可を得ている（コントローラーで切り替える決まりなら、--manual を使う）",
        "G1は吊り具に吊られ、両足が床に着いている",
        "G1の周り2m以内に人がいない。スタッフがすぐに緊急停止できる",
    ],
}


def sent_id(func):
    """SDKの関数のソースから、SetFsmId() に渡す番号を読む。読めなければ None"""
    try:
        m = re.search(r"SetFsmId\(\s*(\d+)\s*\)", inspect.getsource(func))
        return int(m.group(1)) if m else None
    except (OSError, TypeError):
        return None


def get_fsm_id(loco):
    """G1の今の状態の番号を読む（読むだけで、G1は動かない）。読めなければ None"""
    if loco is None:
        return None
    if hasattr(loco, "GetFsmId"):
        try:
            r = loco.GetFsmId()
            if isinstance(r, tuple):
                return int(r[-1]) if r[0] == 0 else None
            return int(r)
        except Exception:
            pass
    try:
        from unitree_sdk2py.g1.loco import g1_loco_api as api
        aid = api.ROBOT_API_ID_LOCO_GET_FSM_ID
        loco._RegistApi(aid, 0)
        for param in ("{}", ""):
            code, data = loco._Call(aid, param)
            if code == 0 and data:
                return int(json.loads(data)["data"])
    except Exception:
        pass
    return None


def speak(kind, voice, audio):
    ja, en = VOICE[kind]
    print(f"[音声] {ja} / {en}")
    proc = None
    if voice in ("mac", "both"):
        try:
            proc = subprocess.Popen(["say", "-v", "Kyoko", ja], stderr=subprocess.DEVNULL)
        except FileNotFoundError:
            print("（Macの say が見つからないため、Macの声は出しません）")
    if voice in ("g1", "both") and audio is not None:
        code = audio.TtsMaker(en, 1)  # 2つ目の引数は話者ID。1は英語
        if code != 0:
            print("G1の声の結果:", code)
    if proc is not None and proc.wait() != 0:  # Kyokoの声が無いときは、標準の声で話す
        subprocess.run(["say", ja])


def confirm(kind):
    print(f"\n{LABEL[kind]}に切り替えます。次を確かめてください:")
    for c in CHECKS[kind]:
        print("  -", c)
    if input("すべて確かめたら yes と入力してください: ").strip().lower() != "yes":
        sys.exit("中止しました（命令は送っていません）")


def wait_for(loco, expected, timeout):
    """状態の番号が expected になるまで待つ。戻り値: "ok" / "unknown" / "mismatch" """
    if loco is None or expected is None:
        return "unknown", None
    t0 = time.time()
    now = None
    while time.time() - t0 < timeout:
        now = get_fsm_id(loco)
        if now is None:
            return "unknown", None
        if now == expected:
            return "ok", now
        time.sleep(0.5)
    return "mismatch", now


def finish(kind, status, now, expected, voice, audio):
    """完了を確かめて声で知らせる。知らせたら True"""
    if status == "ok":
        print(f"状態の番号が {now} になったことを確かめました。")
    else:
        if status == "mismatch":
            print(f"待っても、状態の番号が {expected} になりません（今: {now}）。")
        elif status == "unknown":
            print("状態の番号を読めませんでした。")
        ans = input(f"G1が{LABEL[kind]}になったことを目で確かめたら y、違えば n: ")
        if ans.strip().lower() != "y":
            print("完了の声は出しません。スタッフに状態を確かめてもらってください。")
            return False
    speak(kind, voice, audio)
    return True


def main():
    ap = argparse.ArgumentParser(description="G1のモードを切り替えて、声で知らせる")
    ap.add_argument("mode", choices=["status", "damp", "regular"])
    ap.add_argument("-i", "--interface", required=True, help="有線LANアダプタの名前（例: en7）")
    ap.add_argument("--voice", choices=["mac", "g1", "both", "none"], default="both")
    ap.add_argument("--manual", action="store_true",
                    help="regularのとき、命令を送らず、コントローラーでの切り替えを待つ")
    ap.add_argument("--timeout", type=float, default=10.0, help="状態が変わるのを待つ秒数")
    ap.add_argument("--dry-run", action="store_true", help="G1に命令を送らず、流れだけ確かめる")
    args = ap.parse_args()

    from unitree_sdk2py.g1.loco.g1_loco_client import LocoClient
    loco = audio = None
    if not args.dry_run:
        from unitree_sdk2py.core.channel import ChannelFactoryInitialize
        from unitree_sdk2py.g1.audio.g1_audio_client import AudioClient
        Path("/tmp").mkdir(exist_ok=True)
        ChannelFactoryInitialize(0, args.interface)
        loco = LocoClient()
        loco.SetTimeout(10.0)
        loco.Init()
        if args.voice in ("g1", "both"):
            audio = AudioClient()
            audio.SetTimeout(10.0)
            audio.Init()
        time.sleep(1.0)  # G1とつながるのを少し待つ

    damp_id = sent_id(LocoClient.Damp)
    start_id = sent_id(LocoClient.Start) if hasattr(LocoClient, "Start") else None
    before = get_fsm_id(loco)

    if args.mode == "status":
        import unitree_sdk2py
        print("SDKの場所:", Path(unitree_sdk2py.__file__).parent)
        print("Damp() が送る番号:", damp_id)
        print("Start() が送る番号:", start_id if hasattr(LocoClient, "Start") else "このSDKに Start() はありません")
        print("今の状態の番号:", "読めません" if before is None else before)
        return

    print("今の状態の番号:", "読めません" if before is None else before)

    if args.mode == "damp":
        confirm("damp")
        if args.dry_run:
            print(f"[dry-run] Damp() を送ります（番号 {damp_id}）")
        else:
            r = loco.Damp()
            print("Damp() を送りました" + ("" if r is None else f"（結果: {r}）"))
            if r not in (None, 0):
                sys.exit("G1が命令を受け付けませんでした。スタッフに相談してください。")
        status, now = wait_for(loco, damp_id, args.timeout)
        finish("damp", status, now, damp_id, args.voice, audio)
        return

    # regular
    if args.manual:
        print("\nコントローラーで、レギュラーモードに切り替えてください（操作はスタッフの説明に従う）。")
        input("切り替えが終わったら、Enterを押してください: ")
        now = get_fsm_id(loco)
        print("今の状態の番号:", "読めません" if now is None else now)
        if now is not None and now in (0, damp_id):
            print(f"注意: 番号 {now} は、ゼロトルクかダンピングの番号です。まだ切り替わっていない可能性があります。")
        if finish("regular", "manual", now, None, args.voice, audio):
            print("吊り具を外すタイミングは、スタッフの指示に従ってください。")
        return
    # 安全の決まり（safety.py）：足は動かさない。立ち上がる動きになるので、SDKからの切り替えは使わない
    sys.exit("SDKからレギュラーモードへの切り替えは、足が動くため使わないことにしています。"
             "コントローラーで切り替えて、--manual を付けて実行してください。")
    if not hasattr(LocoClient, "Start"):
        sys.exit("このSDKには Start() がありません。コントローラーで切り替えて、--manual を使ってください。")
    confirm("regular")
    if args.dry_run:
        print(f"[dry-run] Start() を送ります（番号 {start_id}）")
    else:
        r = loco.Start()
        print("Start() を送りました" + ("" if r is None else f"（結果: {r}）"))
        if r not in (None, 0):
            sys.exit("G1が命令を受け付けませんでした。コントローラーでの切り替えを、スタッフに相談してください。")
    status, now = wait_for(loco, start_id, args.timeout)
    if finish("regular", status, now, start_id, args.voice, audio):
        print("吊り具を外すタイミングは、スタッフの指示に従ってください。")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n中止しました")

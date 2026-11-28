"""G1への出力（LED・音声・腕）をまとめたモジュール。

dry_run=True のときはG1に何も送らず、画面に表示するだけ（実機が無くても開発できる）。
使うのは高レベルAPIのみ（AudioClient / G1ArmActionClient）。低レベルAPIは使わない。
humanoid_hackathon_env の Python（unitree_sdk2py が入っている）で動かす（arm_clip.py などから使う）。
"""
import shutil
import subprocess
import threading
import time
from pathlib import Path

from safety import BATTERY_MIN, LOW_MSG, SAFE_ARM, BatteryMonitor, stop_legs

# 動作のあとに腕がその形のまま残るもの（03の資料と同じ）。release arm で戻す
HOLD_ACTIONS = {"shake hand", "high five", "hug", "heart", "right heart",
                "hands up", "x-ray", "right hand up", "reject"}

def message(kind, ctx):
    """kind: ok=貼る前の確認OK / done=貼付後の再確認OK / ng=不一致。ctxは品名・品番など。"""
    ctx = ctx or {}
    item, item_en = ctx.get("item", ""), ctx.get("item_en", "")
    pn = (ctx.get("pn") or "").replace("-", " ")
    expected = (ctx.get("expected") or "").replace("-", " ")
    if kind == "ok":
        return {"ja": f"確認OK。{item}。品番、{pn}。このラベルを貼ってください。",
                "en": f"Check OK. {item_en}. Please attach label {pn}."}
    if kind == "done":
        return {"ja": "貼付後の確認もOKです。梱包に進んでください。",
                "en": "Label verified. Please pack."}
    ja = "品番が違います。貼らないでください。"
    en = "Part number mismatch. Do not attach."
    if expected:
        ja += f"正しい品番は、{expected}です。"
        en += f" Correct label is {expected}."
    return {"ja": ja, "en": en}


LED = {"ok": (0, 255, 0), "done": (0, 255, 0), "ng": (255, 0, 0), "idle": (0, 0, 255)}  # R, G, B
ARM_WAIT = 4.0  # 腕の動作が終わるまで待つ秒数。実機で調整する（前回は待ち時間不足で転倒の報告あり）


class Robot:
    def __init__(self, interface=None, dry_run=True, arm=False, voice="mac",
                 arm_ok="clap", arm_ng="reject", battery_min=BATTERY_MIN, sim_battery=None):
        self.dry_run = dry_run
        self.arm = arm
        self.voice = voice          # mac / g1 / both / none
        self.arm_ok, self.arm_ng = arm_ok, arm_ng
        self._busy = False
        self.audio = None
        self.arm_client = None
        self.action_map = {}
        self.halted = False         # 電池が少ないなどで止めたら True。以後、何も送らない
        self.battery_min = battery_min
        self.battery = None
        for name in (arm_ok, arm_ng):
            if name not in SAFE_ARM:
                raise SystemExit(f"腕の動作「{name}」は使えません（前や下に手を伸ばすため）。使える動作: {sorted(SAFE_ARM)}")
        if dry_run:
            self._log("ドライラン：G1には何も送りません")
            if sim_battery is not None:
                self._start_battery(BatteryMonitor(sim=sim_battery))
            return
        if not interface:
            raise SystemExit("実機で動かすには -i <有線LANアダプタの名前> が必要です（ドライランなら --dry-run）")
        from unitree_sdk2py.core.channel import ChannelFactoryInitialize
        from unitree_sdk2py.g1.audio.g1_audio_client import AudioClient
        Path("/tmp").mkdir(exist_ok=True)
        ChannelFactoryInitialize(0, interface)      # プログラムの最初に1回だけ
        self.audio = AudioClient()
        self.audio.SetTimeout(10.0)
        self.audio.Init()
        if arm:
            from unitree_sdk2py.g1.arm.g1_arm_action_client import G1ArmActionClient, action_map
            self.arm_client = G1ArmActionClient()
            self.arm_client.SetTimeout(10.0)
            self.arm_client.Init()
            self.action_map = action_map
            for name in (arm_ok, arm_ng, "release arm"):
                if name not in action_map:
                    raise SystemExit(f"腕の動作名が見つかりません: {name}（候補: {sorted(action_map)}）")
        time.sleep(1.0)                              # G1とつながるのを少し待つ
        self.audio.SetVolume(100)
        self.led(*LED["idle"])
        self._start_battery(BatteryMonitor(sim=sim_battery))

    # ---- 電池の見張り（1秒ごと）。少なくなったら、すべて止める ----
    def _start_battery(self, mon):
        self.battery = mon
        threading.Thread(target=self._watch_battery, daemon=True).start()

    def _watch_battery(self):
        warned = False
        time.sleep(3.0)                              # 最初の電池の状態が届くのを待つ
        while not self.halted:
            soc = self.battery.read()
            if soc is None and not warned:
                self._log("注意：電池の残量を読めません（safety.py で確かめてください）")
                warned = True
            if soc is not None and soc <= self.battery_min:
                self.halt(f"電池の残量 {soc}%")
                return
            time.sleep(1.0)

    def battery_soc(self):
        return self.battery.read() if self.battery else None

    def halt(self, reason=""):
        """すべての操作を止める。腕を戻し、足は止める命令だけ送り、その場で立ったまま何もしない"""
        if self.halted:
            return
        self.halted = True
        self._log(f"停止します（{reason}）。以後、声・LED・腕の命令は送りません")
        t0 = time.time()
        while self._busy and time.time() - t0 < 10:  # 動作の途中なら、終わるのを待つ
            time.sleep(0.1)
        if not self.dry_run:
            try:
                if self.arm and self.arm_client:
                    self.arm_client.ExecuteAction(self.action_map["release arm"])  # 腕を元に戻す
                stop_legs()                                                     # 速さ0（歩かせない）
            except Exception as e:
                self._log(f"停止の命令でエラー: {e!r}")
        else:
            self._log("腕を戻す・足を止める命令（ドライランなので送らない）")
        self.led(*LED["ng"])
        self.speak_text(*LOW_MSG)

    # ---- 状態 ----
    @property
    def busy(self):
        return self._busy

    def _log(self, msg):
        print(f"[{'DRY' if self.dry_run else 'G1'}] {msg}", flush=True)

    def _sleep(self, sec):
        time.sleep(0.2 if self.dry_run else sec)

    # ---- 部品 ----
    def led(self, r, g, b):
        self._log(f"LED ({r},{g},{b})")
        if not self.dry_run:
            code = self.audio.LedControl(r, g, b)
            if code != 0:
                self._log(f"LedControl 結果コード {code}")

    def say(self, kind, ctx=None):
        self.speak_text(**message(kind, ctx))

    def speak_text(self, ja, en):
        msg = {"ja": ja, "en": en}
        if self.voice in ("mac", "both"):
            self._log(f"say(Mac): {msg['ja']}")
            if not self.dry_run and shutil.which("say"):
                subprocess.Popen(["say", "-v", "Kyoko", msg["ja"]])
        if self.voice in ("g1", "both"):
            self._log(f"say(G1, 英語): {msg['en']}")
            if not self.dry_run:
                code = self.audio.TtsMaker(msg["en"], 1)   # 話者ID 1 = 英語
                if hasattr(self.audio, "tts_index"):
                    self.audio.tts_index += 1               # 続けて話すときは番号を進める
                if code != 0:
                    self._log(f"TtsMaker 結果コード {code}")

    def arm_hold(self, name):
        """決まった動作をして、その形のまま保つ（release arm を送らない）。右手を上げて待つときに使う"""
        if self.halted or name not in SAFE_ARM:
            self._log(f"腕（保つ）: {name} は送りません")
            return -1
        self._log(f"腕（保つ）: {name}")
        if self.dry_run or not self.arm:
            return 0
        code = self.arm_client.ExecuteAction(self.action_map[name])
        if code != 0:
            self._log(f"ExecuteAction({name}) 結果コード {code}")
        return code

    def arm_release(self):
        """腕を下ろして、G1のふだんの姿勢に戻す"""
        self._log("腕を下ろす（release arm）")
        if self.dry_run or not self.arm:
            return 0
        return self.arm_client.ExecuteAction(self.action_map["release arm"])

    def do_arm(self, name):
        if name not in SAFE_ARM:
            self._log(f"腕の動作「{name}」は使わない決まりです（前や下に手を伸ばすため）。送りません")
            return
        self._log(f"腕: {name}")
        if self.dry_run or not self.arm:
            self._sleep(ARM_WAIT)
            return
        code = self.arm_client.ExecuteAction(self.action_map[name])
        if code != 0:
            self._log(f"ExecuteAction({name}) 結果コード {code}（0以外は受け付けていない。04を参照）")
            return
        if name in HOLD_ACTIONS:
            time.sleep(2.0)
            code = self.arm_client.ExecuteAction(self.action_map["release arm"])
            self._log(f"腕を戻す 結果コード {code}")
        time.sleep(ARM_WAIT)

    # ---- 結果の通知（別スレッドで実行し、映像を止めない）----
    def notify(self, kind, ctx=None):
        if self._busy or self.halted:
            return False
        self._busy = True
        threading.Thread(target=self._run, args=(kind, ctx), daemon=True).start()
        return True

    def announce(self, ja, en, rgb, arm_name=None):
        """任意の文を知らせる（LED→声→腕）。別スレッドで実行。忙しいとき・止めたあとは False"""
        if self._busy or self.halted:
            return False
        self._busy = True
        threading.Thread(target=self._run_text, args=(ja, en, rgb, arm_name), daemon=True).start()
        return True

    def _run_text(self, ja, en, rgb, arm_name):
        try:
            self.led(*rgb)
            self.speak_text(ja, en)
            if self.arm and arm_name:
                self.do_arm(arm_name)
            else:
                self._sleep(2.0)
            self.led(*LED["idle"])
        except Exception as e:  # デモ中に落とさない
            self._log(f"エラー: {e!r}")
        finally:
            self._busy = False

    def wait(self):
        while self._busy:
            time.sleep(0.05)

    def _run(self, kind, ctx):
        try:
            self.led(*LED[kind])
            self.say(kind, ctx)
            if self.arm:
                self.do_arm(self.arm_ng if kind == "ng" else self.arm_ok)
            else:
                self._sleep(2.0)
            self.led(*LED["idle"])
        except Exception as e:  # デモ中に落とさない
            self._log(f"エラー: {e!r}")
        finally:
            self._busy = False

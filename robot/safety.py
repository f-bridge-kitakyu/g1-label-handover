"""安全の決まり（robot_actions.py の Robot を使う全部のツールに効く）。

1) 足は動かさない
   歩行・その場で回る・姿勢の切り替え（立つ・座る・ダンピングなど）の命令は送らない。
   例外は、止める命令 StopMove()（速さ0）だけ。電池が少ないときに、念のため1回送る。
2) 机や物を傷つけない
   腕は、胸の高さで動く決まった動作だけを使う。前や下に手を伸ばす動作（握手・ハイタッチ・ハグなど）は使わない。
3) 電池が少ないときは、すべて止める
   残量が 20%（--battery-min）以下になったら、それ以降の声・LED・腕の命令をすべて止める。
   腕を元に戻し、その場で立ったまま何もしない状態にして「電池の容量が少ないです」と知らせる。
   レギュラーモードのまま立っている状態は変えない（モードの切り替えはしない）。

電池の残量の確認（G1は動かない。最初に1回、読めるかを確かめる）:
    pixi run g1 battery                       # g1-label-handover のフォルダで
    pixi run python scripts/safety.py -i en7  # humanoid_hackathon_env/scripts/ に置いたとき
"""
import argparse
import importlib
import threading
import time
from pathlib import Path

# 使ってよい腕の動作（胸の高さで動く）。これ以外は送らない
SAFE_ARM = {"clap", "reject", "right hand up", "hands up", "high wave", "face wave",
            "heart", "right heart", "two-hand kiss", "left kiss", "right kiss", "release arm"}
# 使わない腕の動作（前や下に手を伸ばす・体の前で大きく動かす）
FORBIDDEN_ARM = {"shake hand", "high five", "hug", "x-ray"}

BATTERY_MIN = 20
LOW_MSG = ("電池の容量が少ないです。すべての操作を止めました。", "Battery is low. All operations are stopped.")

# 電池の状態が届く場所の候補（G1の機体によって違う可能性があるので、順に試す）
BMS_TOPICS = [("rt/lf/bmsstate", "unitree_hg"), ("rt/bmsstate", "unitree_hg")]


class BatteryMonitor:
    """電池の残量（%）を受け取り続ける。読むだけで、G1には何も送らない"""

    def __init__(self, sim=None):
        self.soc, self.t, self.topic = None, 0.0, None
        self.sim = sim                    # 試験用：残量を返す関数
        self.subs = []
        if sim is not None:
            return
        from unitree_sdk2py.core.channel import ChannelSubscriber
        for topic, pkg in BMS_TOPICS:
            try:
                kind = getattr(importlib.import_module(f"unitree_sdk2py.idl.{pkg}.msg.dds_"), "BmsState_")
            except (ImportError, AttributeError):
                continue
            sub = ChannelSubscriber(topic, kind)
            sub.Init(lambda msg, topic=topic: self._on(msg, topic), 10)
            self.subs.append(sub)

    def _on(self, msg, topic):
        soc = getattr(msg, "soc", None)
        if soc is not None:
            self.soc, self.t, self.topic = int(soc), time.time(), topic

    def read(self):
        """今の残量（%）。5秒以上届いていなければ None"""
        if self.sim is not None:
            return self.sim()
        return self.soc if self.soc is not None and time.time() - self.t < 5 else None


def stop_legs():
    """足を止める命令（速さ0）を1回送る。歩かせる命令ではない"""
    from unitree_sdk2py.g1.loco.g1_loco_client import LocoClient
    c = LocoClient()
    c.SetTimeout(3.0)
    c.Init()
    c.StopMove()


def main():
    ap = argparse.ArgumentParser(description="電池の残量を確かめる（G1は動かない）")
    ap.add_argument("-i", "--interface", required=True, help="有線LANアダプタの名前（例: en7）")
    ap.add_argument("--seconds", type=float, default=8)
    a = ap.parse_args()
    from unitree_sdk2py.core.channel import ChannelFactoryInitialize
    Path("/tmp").mkdir(exist_ok=True)
    ChannelFactoryInitialize(0, a.interface)
    mon = BatteryMonitor()
    print("電池の状態を待っています（候補:", ", ".join(t for t, _ in BMS_TOPICS), "）")
    t0 = time.time()
    while time.time() - t0 < a.seconds:
        time.sleep(1.0)
        soc = mon.read()
        print("残量:", "読めません" if soc is None else f"{soc}%（{mon.topic}）")
    if mon.read() is None:
        print("電池の残量を読めませんでした。スタッフに、電池の状態が届く場所（トピック名）を確かめてください。")


if __name__ == "__main__":
    main()

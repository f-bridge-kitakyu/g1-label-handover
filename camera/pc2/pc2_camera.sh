#!/bin/bash
# G1 の頭部カメラの配信（PC2）を、Mac から操作する。PC2 のターミナルに入らなくてよい
#
# 使い方（Mac、g1-label-handover のフォルダで）:
#   bash camera/pc2/pc2_camera.sh status   # 配信が動いているか・カメラを使っているプログラム・開けるカメラの番号
#   bash camera/pc2/pc2_camera.sh start    # 配信のプログラムを送り、カメラが開けるのを確かめてから配信を始める（ssh が切れても続く）
#   bash camera/pc2/pc2_camera.sh stop     # 配信を止める（カメラを放してから終わる）
#   bash camera/pc2/pc2_camera.sh reset    # カメラが固まったとき: リセットする（USB の抜き差しと同じ。スタッフに一声かけてから）
# パスワードは最初の 1 回だけ聞かれる（10 分間はつなぎ直さない）
set -u
PC2="${PC2:-unitree@192.168.123.164}"
DEV="${DEV:-4}"           # カラーの口の番号（find_camera.py で確かめる）
SIZE="${SIZE:---width 1280 --height 720}"
PY='~/G1_ROBOT_VR/miniforge3/envs/teleimager/bin/python'   # teleimager の環境の Python
HERE="$(cd "$(dirname "$0")" && pwd)"
SSH=(ssh -o ControlMaster=auto -o ControlPath=/tmp/pc2-cam-%r@%h -o ControlPersist=10m -o ConnectTimeout=5 "${PC2}")
SCP=(scp -o ControlMaster=auto -o ControlPath=/tmp/pc2-cam-%r@%h -o ControlPersist=10m -o ConnectTimeout=5)

cameras() {  # 開けるカメラの番号（警告は出さない）
  "${SSH[@]}" "cd ~/cam_probe && ${PY} find_camera.py 2>/dev/null"
}

color_ok() {
  cameras | grep -q "^${DEV} True"
}

case "${1:-status}" in
  status)
    echo "== 配信のプログラム（PC2）"
    "${SSH[@]}" "pgrep -af '[c]am_stream.py' || echo '（動いていない）'"
    echo "== カメラを使っていそうなプログラム（PC2）"
    "${SSH[@]}" "ps aux | grep -iE '[r]ealsense|[i]mage_server|[t]eleimager|[v]ideohub|[c]am_stream' || echo '（なし）'"
    echo "== 開けるカメラ（${DEV} が True ならカラーが使える）"
    cameras
    ;;
  stop)
    "${SSH[@]}" "pkill -f '[c]am_stream.py'; sleep 3; pgrep -af '[c]am_stream.py' || echo '配信を止めました'"
    ;;
  reset)
    # USB をつなぎ直すのと同じ（USBDEVFS_RESET）。sudo は使わない。権限が無ければ何もしない
    echo "カメラ（RealSense）の USB をリセットします"
    "${SSH[@]}" "pkill -f '[c]am_stream.py'; sleep 2" || true
    "${SSH[@]}" "${PY} -" <<'PYEOF'
import fcntl, glob, os
USBDEVFS_RESET = 21780  # _IO('U', 20)
found = False
for d in glob.glob("/sys/bus/usb/devices/*"):
    try:
        vendor = open(d + "/idVendor").read().strip()
        product = open(d + "/product").read().strip()
        bus, dev = int(open(d + "/busnum").read()), int(open(d + "/devnum").read())
    except (OSError, ValueError):
        continue
    if vendor != "8086" or "RealSense" not in product:
        continue
    found = True
    node = f"/dev/bus/usb/{bus:03d}/{dev:03d}"
    if not os.access(node, os.W_OK):
        print(f"{product}（{node}）: リセットする権限がありません")
        continue
    fd = os.open(node, os.O_WRONLY)
    try:
        fcntl.ioctl(fd, USBDEVFS_RESET, 0)
        print(f"{product}（{node}）: リセットしました")
    finally:
        os.close(fd)
if not found:
    print("RealSense が USB に見つかりません")
PYEOF
    echo "10 秒待ってから、開けるカメラを確かめます"
    sleep 10
    cameras
    if color_ok; then
      echo "カメラ ${DEV} が使えます。次は: bash camera/pc2/pc2_camera.sh start"
    else
      echo "カメラ ${DEV} はまだ開けません。スタッフに PC2 の再起動を頼んでください"
    fi
    ;;
  start)
    "${SCP[@]}" "${HERE}/cam_stream.py" "${HERE}/find_camera.py" "${PC2}:~/cam_probe/" || exit 1
    "${SSH[@]}" "pkill -f '[c]am_stream.py'; sleep 2" || true
    if ! color_ok; then
      echo "カメラ ${DEV}（カラー）が開けません。30 秒待って、もう一度 start してください"
      echo "2 回続けてだめなら: bash camera/pc2/pc2_camera.sh reset（スタッフに一声かけてから）"
      cameras
      exit 1
    fi
    "${SSH[@]}" "cd ~/cam_probe && nohup ${PY} cam_stream.py ${DEV} ${SIZE} > cam.log 2>&1 < /dev/null & sleep 3; tail -2 ~/cam_probe/cam.log"
    # カメラを開くのに数秒かかる（開くまで配信の口が開かない）。15 秒まで待つ
    code=000
    for _ in $(seq 1 15); do
      code=$(curl -s --noproxy '*' -o /dev/null -m 3 -w '%{http_code}' "http://${PC2#*@}:8080/snapshot.jpg")
      [ "${code}" = "200" ] && break
      sleep 1
    done
    if [ "${code}" = "200" ]; then
      echo "配信しています: http://${PC2#*@}:8080/stream"
    else
      echo "配信に届きません（HTTP ${code}）。bash camera/pc2/pc2_camera.sh status で確かめてください"
      exit 1
    fi
    ;;
  *)
    echo "使い方: bash camera/pc2/pc2_camera.sh status|start|stop|reset"
    exit 2
    ;;
esac

# G1 起動・操作ガイド（2026-11-29 ハッカソン当日版）

ライブ判定の画面を観客に見せながら、G1 の腕を動かしてデモする手順。

- ライブ判定の画面（`pixi run g1 live`）と本番（`main.py`）は別々のプログラム
- PC2 のカメラ配信は複数のプログラムが同時に受け取れるので、2つを並べて動かせる

---

## ターミナル構成（3つ）

| ターミナル | 役割 |
|---|---|
| ターミナル1 | カメラ配信の起動・腕リセット・状態確認 |
| ターミナル2 | ライブ判定ウィンドウ（観客に見せる画面） |
| ターミナル3 | 本番（Enter で判定 → 腕を動かす） |

外部モニター／プロジェクターをつなぐ場合は、ライブ判定のウィンドウをそちらへドラッグする。ターミナルは Mac 側に置く。

---

## 起動手順

### ターミナル1 — カメラ配信を起動（カメラ4）

```bash
cd ~/Documents/20261128-九工大Hack/g1-label-handover
bash camera/pc2/pc2_camera.sh stop
bash camera/pc2/pc2_camera.sh start
```

- `配信しています: http://192.168.123.164:8080/stream` が出れば OK
- PC2 側でバックグラウンド起動するので、PC2 に SSH したターミナルを開いておく必要はない
- PC2 のパスワードを聞かれたら入力する（ユーザー名・パスワードはスタッフに確かめる。docs/g1_setup.md）

続けて腕をリセットする。

```bash
pixi run g1 arm reset --real
```

### ターミナル2 — ライブ判定ウィンドウ（観客に見せる画面）

```bash
cd ~/Documents/20261128-九工大Hack/g1-label-handover
pixi run g1 live --no-voice
```

- 声は本番側が話すので、`--no-voice` で二重に話さないようにする
- `s` キー：静止画を保存　`q` / `Esc`：終了

### ターミナル3 — 本番（腕を動かす）

```bash
cd ~/Documents/20261128-九工大Hack/g1-label-handover
pixi run python main.py --config configs/g1.yaml --real
```

- 安全確認に `y` で開始

---

## デモ1回分の流れ

1. 部品を黄色の枠の中に置く
2. ライブ画面の判定を指して説明する（例：「ラベル1、緑、一致なので右へ送ります」）
3. ターミナル3で **Enter**
4. 5秒間撮影して多数決で判定 → 声で知らせる → 腕が動く
5. 次の部品を置いて 2 に戻る。終わるときは `q`

---

## ライブ画面の見方（観客への説明用）

| 表示 | 意味 |
|---|---|
| 黄色の細い枠 | 検査位置。この中の部品だけを判定する |
| 緑の太枠と `-> OK (right)` | ラベルが一致 → 右（梱包）へ押し出す |
| 赤の太枠と `-> NG (left)` | ラベルが違う → 左（貼り直し）へ戻す |
| オレンジの `label None -> NG (left)` | ラベルが読めない → 安全側に倒して左へ戻す |
| `nothing` | 何も見えていない |
| `part 0 / 1 / 2` | 部品の種類（0＝緑、1＝黒、2＝白） |
| `label` / `expected` | 読み取った付箋の番号 / 正しい番号 |
| 左上の `fps` / `judge` | 映像の速さ / 1秒あたりの判定回数 |

---

## 注意点

- **最初の1個は必ず右へ行く。** `configs/g1.yaml` の `first_pass: true` により、起動直後の1件目は判定に関係なく合格扱い。画面が NG でも右へ動くので、観客の前では一言説明する。不要なら `first_pass: false` に変える
- **画面と本番の判定は別々に計算している。** 画面はその瞬間の1枚、本番は Enter 後 5 秒間の多数決。部品を置いて画面の判定が落ち着いてから Enter を押すと、両者がずれない
- **画像認識が2つ同時に走る。** Mac が重くなると、画面左上の `judge` が下がる
- **実機を動かす前に**、両隣の人に声をかけ、非常停止（リモコン）を手元に用意する

### 1個ずつ説明しながら止めたいとき（--step）

判定を声と画面で知らせたあと「動かすなら Enter、動かさないなら n」と確認してから腕を動かす。判定に使った画像も `outputs/logs/` に保存される。

```bash
pixi run python main.py --config configs/g1.yaml --real --step
```

---

## エラーと対処法

### カメラが届かない

```
RuntimeError: カメラの映像が 5 秒届きません
```

```bash
# 配信が動いているか・開けるカメラ番号（True のもの）を確認
bash camera/pc2/pc2_camera.sh status

# 止めてから起動し直す
bash camera/pc2/pc2_camera.sh stop
bash camera/pc2/pc2_camera.sh start

# 配信の確認（200 が出れば OK）
curl -s -o /dev/null -w '%{http_code}' http://192.168.123.164:8080/snapshot.jpg
```

### `start` が「カメラ 4 が開けません」で止まる

**カメラ2では代用しない。** カメラ2は赤外線（白黒）で、部品もラベルも判定できない。カラーはカメラ4。

1. 30秒待ってもう一度 `bash camera/pc2/pc2_camera.sh start`
2. だめなら、スタッフに一声かけてからカメラをリセットする（USB の抜き差しと同じ）
   ```bash
   bash camera/pc2/pc2_camera.sh reset
   ```
   「カメラ 4 が使えます」と出たら `bash camera/pc2/pc2_camera.sh start`
3. 「まだ開けません」「権限がありません」と出たら、スタッフに PC2 の再起動を頼む

当日の実績: PC2 の再起動後にカメラ4が開けなくなったが、`reset` で開けるようになった。

### ライブ画面が白黒 / `label` がずっと `None` のまま

白黒の映像は赤外線のカメラ（2番）。カメラ4で配信し直す（`pc2_camera.sh stop` → `start`、開けなければ上の `reset`）。配信し直したら、判定の画面を `q` で閉じて開き直す。

### 部品が黄色の枠に入らない

カラーの映像で、部品を置く位置が黄色の枠（検査位置）の中か確かめる。ずれていたら `pixi run live` を開き、`r` キーで枠を囲み直す。

### `start` がファイルのコピーのあとで止まる

15秒待ってから Ctrl+C。そのあと `配信しています` と出れば配信は続いている。`curl` で `200` が返るかで確かめる。

### SSH でカメラを直接起動する（`start` が使えないとき）

```bash
ssh unitree@192.168.123.164 "cd ~/cam_probe && nohup ~/G1_ROBOT_VR/miniforge3/envs/teleimager/bin/python cam_stream.py 4 --width 1280 --height 720 > cam.log 2>&1 < /dev/null &"
sleep 10
curl -s -o /dev/null -w '%{http_code}' http://192.168.123.164:8080/snapshot.jpg
```

- `000` が返ったら、配信が起動していない。理由は `ssh unitree@192.168.123.164 "tail -5 ~/cam_probe/cam.log"` で見る（`camera 4 open failed` ならカメラが固まっている → `reset`）
- SSH のコマンドが返ってこないときは、10秒待って Ctrl+C し、`curl` の行だけ実行する

### `ssh: connect to host 192.168.123.164 port 22: No route to host`

PC2 にネットワークで届いていない。G1 の再起動直後は、PC2 が立ち上がるまで1〜2分かかる。

```bash
ifconfig en7 | grep -E "inet |status"   # 192.168.123.99 と status: active が出れば Mac 側は正常
ping -c 3 192.168.123.161               # PC1
ping -c 3 192.168.123.164               # PC2
```

- 両方届かない → ケーブル・アダプタ・G1 の電源を確認
- PC1 だけ届く → PC2 の起動待ち。1〜2分してからもう一度
- `stop` / `start` で `Control socket connect` のエラーが出たら `rm -f /tmp/pc2-cam-*` してからやり直す

### ライブ画面が止まる・真っ黒になる

`curl` で `200` が返るか確認し、返らなければ配信を再起動する（「カメラが届かない」と同じ）。

### 「この OpenCV は画面を出せません」と出る

`pixi run live` で映像だけ表示する（判定の表示は出ない）。

### 腕が変な位置で止まった・変な動きをした

```bash
pixi run g1 arm reset --real
```

### `python` コマンドが見つからない

```
zsh: command not found: python
```

`python3` または `pixi run python` を使う。

### cv2 が見つからない（cam_stream.py を Mac で実行したとき）

```
ModuleNotFoundError: No module named 'cv2'
```

cam_stream.py は PC2（G1 内部）で動かすもの。Mac では実行しない（`pc2_camera.sh start` を使う）。

---

## 状態確認コマンド

```bash
# カメラ状態
bash camera/pc2/pc2_camera.sh status

# G1 接続確認（動かさない）
pixi run g1 check

# 腕の状態確認
pixi run g1 arm status

# 腕リセット
pixi run g1 arm reset --real
```

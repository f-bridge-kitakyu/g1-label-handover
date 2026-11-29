# G1 とつないで、ユースケースを動かす

部品を検査位置に置いて Enter を押すと、G1 が次の順に動きます。

1. 頭部カメラで撮る
2. 部品の種類（0 green / 1 black / 2 white）を、チームで学習した YOLO11n で見分ける
3. 部品の枠の中の、付箋の番号（1 / 2 / 3）を読む
4. 紐づけ定義と照合する
5. 一致なら右へ押し出す（push_right）。不一致・読めないなら左へ押し戻す（push_left）

設定は `configs/g1.yaml` です。紐づけ定義は `configs/label_map_g1.yaml` で、0 green = 1、1 black = 2、2 white = 3 です（画面とログの `part=` は、この番号で出ます）。既定の環境（`pixi run …`）のまま動きます。YOLO は NumPy で動かすので、vision の環境は要りません。

> 実機を動かす前に: スタッフが立ち会い、リモコン（非常停止）を手元に置きます。両隣の作業者に声をかけます。G1 の脚には命令を送りません。腕だけが動きます。

## 0. 全体のつながり

```mermaid
flowchart LR
    Mac["Mac<br/>192.168.123.99<br/>このリポジトリ"] -- 有線 LAN --- PC1["G1 の PC1<br/>192.168.123.161<br/>動きの制御（DDS）"]
    Mac -- 有線 LAN --- PC2["G1 の PC2<br/>192.168.123.164<br/>頭部カメラ"]
    PC2 -- "映像 http://…:8080/stream" --> Mac
    Mac -- "腕の命令 rt/arm_sdk<br/>（robot/arm_clip.py）" --> PC1
```

| どこで | 何を | 使うもの |
|---|---|---|
| Mac（このリポジトリ） | 全体の流れ・画像認識・照合 | `pixi run …`（Python 3.11、NumPy・OpenCV だけ） |
| Mac（配布環境 `humanoid_hackathon_env`） | G1 との通信（unitree_sdk2py・CycloneDDS） | `robot/` のツールを、この環境の Python で動かす（`pixi run g1 …` が自動で使う） |
| G1 の PC2 | 頭部カメラの映像の配信 | `camera/pc2/cam_stream.py`（teleimager の環境） |

## 1. 最初に 1 回だけ

1. **このリポジトリの環境を作る。**
   ```bash
   cd ~/Documents/20261128-九工大Hack/g1-label-handover
   pixi install
   ```
2. **配布環境を作る**（unitree_sdk2py が入る）。
   ```bash
   cd ~/humanoid_hackathon_env
   pixi install
   pixi run verify-sdk    # 「unitree_sdk2py & cyclonedds loaded successfully!」と出れば OK
   ```
   - 置き場所が `~/humanoid_hackathon_env` でないときは、`configs/g1.yaml` の `arm_clip.env_dir` を直します。
3. **PC2 に配信のプログラムを置く。** PC2 のユーザー名（ふつう `unitree`）とパスワードは、スタッフに確かめます。
   ```bash
   ssh unitree@192.168.123.164 "mkdir -p ~/cam_probe"
   scp camera/pc2/cam_stream.py camera/pc2/find_camera.py unitree@192.168.123.164:~/cam_probe/
   ```

## 2. G1 とつなぐ（毎回）

1. **有線 LAN をつなぐ。** Mac と G1 を LAN ケーブルでつなぎます。
2. **Mac の IP を決める。**
   1. システム設定 → ネットワーク → 有線 LAN のアダプター → 詳細 → TCP/IP を開く。
   2. IPv4 の構成を「手入力」にする。
   3. IP アドレスを `192.168.123.99`、サブネットマスクを `255.255.255.0` にする。ルーターは空のままにする。

   アダプターの名前（例: `en7`）は、`ifconfig` で `192.168.123.99` が付いている名前です。違うときは、`configs/g1.yaml` の `arm_clip.interface` を直します。
3. **G1 をレギュラーモードで立たせる。** 電源を入れ、スタッフの手順どおりコントローラーで切り替えます（ダンピング → レギュラー）。G1 は吊り具に吊った状態で行います。
4. **PC2 で映像を配信する**（ターミナルを 1 つ使い、開いたままにする）。
   ```bash
   ssh unitree@192.168.123.164
   conda activate teleimager
   cd ~/cam_probe
   python find_camera.py                            # 初回や再起動のあと。カラーの口の番号を確かめる（ふつう 4）
   python cam_stream.py 4 --width 1280 --height 720 # 番号を入れる。ラベルの字を読みやすくするため 1280x720
   ```
5. **つながっているかを確かめる**（Mac、このリポジトリのフォルダで。G1 は動きません）。
   ```bash
   pixi run g1 check
   ```
   全部 `OK` になれば、つながっています。`NG` の項目は、下の「うまくいかないとき」を見て直します。

   | 項目 | 確かめること |
   |---|---|
   | 配布環境の Python | unitree_sdk2py の入った Python がある |
   | 有線 LAN | アダプターがあり、Mac の IP が 192.168.123.x |
   | PC1・PC2 | ping が届く |
   | 頭部カメラ | 映像が 1 枚届く（`outputs/snapshots/` に保存） |
   | G1 の状態と電池 | 関節の状態が届く。電池が 20% より多い |
   | G1 のモード | ゼロトルク・ダンピングではない |
   | 腕の動きの登録 | `push_right` / `push_left` の記録がある |
   | 画像認識 | カメラの 1 枚で、部品とラベルが読めるか |

## 3. 検査位置と画像認識を合わせる

1. **映像を見る。**
   ```bash
   pixi run live
   ```
   キー: `q` で終了、`s` で静止画を保存、`r` で検査位置を囲む。
2. **検査位置を決める。**
   1. 机の上に、部品を置く場所の目印を付ける。
   2. `r` を押し、その場所をマウスで囲んで Enter を押す。
   3. 表示された `inspection_roi: [...]` を、`configs/g1.yaml` に書く。

   押し出したあとの部品が入らない広さにします。入ると、押し出したあとの部品を見てしまうことがあります。

   **自動で決めるとき:** 部品を 1 つだけ印に置き、手を離してから次を実行します。部品の枠を、幅・高さの半分ずつ広げた範囲を `configs/g1.yaml` に書きます。`outputs/snapshots/roi_check.jpg` で、黄色の枠が印の周りに合っているかを確かめます。
   ```bash
   pixi run g1 roi             # 書かずに見るだけなら --dry-run
   ```
3. **部品とラベルが読めるかを確かめる。**
   1. ラベルを貼った部品を検査位置に置き、`s` で保存する。
   2. 保存した画像で、実機と同じ設定の認識を試す。
   ```bash
   pixi run g1 image outputs/snapshots/<保存した画像>.jpg --save outputs/check.jpg
   ```
   出力の例は `部品 0、ラベル 1（正しいラベル 1）→ 一致 → 右へ` です。`outputs/check.jpg` には、部品の枠が描かれます。
   - **部品が None、または違う種類のとき:** 枠の位置と種類を見ます。
     - 確かさが低いだけなら、`configs/g1.yaml` の `yolo.min_confidence`（初期 0.5）を少し下げます。
     - 種類が違うときは、G1 のカメラの画像を足して学習し直します。スマホで撮った正解データの写真では、付箋は正しく囲めましたが、どれも white と判定しました（確かさ 0.2〜0.4）。G1 のカメラの映像で必ず確かめてください。
     - 学習し直した重みは、`perception/models/parts_yolo11n.pt` に置き換えます（種類の番号の順は変えない）。
   - **ラベルが None のとき:** G1 のカメラで撮った画像から、見本の字を足します。付箋が 1 枚だけ写った画像を使い、番号ごとに 1 回ずつ足します。
     ```bash
     pixi run python -m perception.digit_label_reader --learn 1 outputs/snapshots/<番号1の画像>.jpg
     ```
     付箋の字は、G1 から見て正しい向きにします（傾きは ±40 度まで）。太い黒のペンで大きく書きます。
   - **PaddleOCR で読みたいとき:** `configs/g1.yaml` の `label_reader` を `paddleocr` にします。そのうえで、vision の環境で動かします（`pixi run -e vision python main.py --config configs/g1.yaml --real`）。初回はモデルのダウンロードが要ります。

4. **ライブ映像で判定を確かめる**（腕は動きません）。判定がそろうと、Mac が声で知らせます。
   ```bash
   pixi run g1 live              # 声を出さないときは --no-voice
   ```
   - 検査位置に部品を 1 つだけ置きます。ほかの部品は映らない所へどけます（となりの付箋を読むことがあるため）。
   - 「1、緑、一致」のように、読んだラベル・部品・照合の結果を話します。実機なら、一致は右へ、それ以外は左へ押します。
   - 「緑、ラベルが読めません」は、部品は見えたがラベルを読めないときです。付箋を G1 から見て正しい向きにし、平らに貼り直します。
   - 部品を取ると、次に置いた部品をまた話します。判定の記録は `outputs/logs/live_judge_*.csv` に残ります。
   - 画面の枠の色: 緑は一致、赤は不一致、橙は部品かラベルのどちらかが見えないとき。黄色の線は検査位置です。

## 4. 動かす

1. **腕の姿勢をリセットする**（G1 のふだんの姿勢に戻す）。このあと、G1 の体は押さないでください。
   ```bash
   pixi run g1 arm reset --real
   ```
2. **押す動きを 1 回ずつ確かめる**（最初の 1 回だけ。遅く動きます）。
   ```bash
   pixi run g1 arm play push_right --real --speed 0.5
   pixi run g1 arm play push_left --real --speed 0.5
   ```
3. **通しで動かす。** 始めに確認を聞かれます。両隣に声をかけ、リモコンを手元に用意してから `y` を押します。
   ```bash
   pixi run python main.py --config configs/g1.yaml --real
   ```
   - 部品を検査位置に置き、手を離してから Enter を押します。G1 が判定し、押し出すか押し戻します。
   - 画面に 1 行ずつ結果が出ます（例: `#1 OK part=0 label=1 expected=1 → hand_over_right`。part の 0 は green）。同じ内容が `outputs/logs/` に残ります。
   - `q` で終わります。
4. **止めるとき**
   - 押している途中で Ctrl+C を押すと、腕は来た道を戻り、初期姿勢に戻ってから止まります。
   - 危ないときは、迷わずリモコンで止めます。

次のときは、その場で止まります（腕は初期姿勢に戻ります）。

- カメラの映像が 5 秒届かない
- 腕が何かに当たった
- 電池が 20% 以下になった（「電池の容量が少ないです」と知らせます）

## 5. 腕の動きを記録し直す（再学習）

押す位置がずれたときや、部品の置き場所を変えたときは、腕の動きを記録し直します。記録は `motion/clips/` に直接保存されます。前の記録は `motion/clips/backup/` に自動で残ります（git には入りません）。

| 動作 | 記録の名前 |
|---|---|
| 右へ押し出す（`hand_over_right`） | `push_right` |
| 左へ押し戻す（`return_left`） | `push_left` |

下の例は `push_right` です。左へ押す動きは `push_left` に読み替えてください。どちらも左手だけで押します。

1. **今の記録を残す:** `pixi run g1 arm backup`
2. **腕の姿勢をリセットする:** `pixi run g1 arm reset --real`。このあと、G1 の体（胴や脚）は押さないでください。体がずれると、再生したときに押す位置もずれます。
3. **記録する:** `pixi run g1 arm teach push_right --real`
   - teach を始めたときの腕の姿勢が「初期姿勢」になります。再生はこの姿勢から始まり、最後にここへ戻ります。
   - 次の操作を、押し終わるまでくり返します。
     1. 左腕を手で支えてから `fl` を打つ（左腕だけ力が抜ける）。
     2. 左腕を次の位置へ動かし、`h` で止める。
     3. 止まった位置を確かめて、`s` で記録する。
   - 右腕は動かしません（`f` と `fr` は使いません）。
   - 最後の記録は、机から離れた姿勢（上に持ち上げた姿勢）にします。
   - `u` で最後の記録を消せます。`q` で初期姿勢に戻って保存します。
4. **記録を確かめる（G1 は動かない）:** `pixi run g1 arm show push_right`。「※右腕も動いています」と出たら、記録し直すか、次の 6 で直します。
5. **遅く再生して確かめる:** `pixi run g1 arm play push_right --real --speed 0.5`
6. **少しずれているだけなら、数字で直す:** `pixi run g1 arm edit push_right --real`

   | 打つもの | すること |
   |---|---|
   | `n`（または Enter） | 次の姿勢へ動く |
   | `p` | 前の姿勢へ戻る |
   | `g 3` | 姿勢 3 へ動く（`g 0` は初期姿勢） |
   | `lel +5` | 左ひじを 5 度動かす（1 回 15 度まで） |
   | `r` | 今の姿勢で、この姿勢を置き換える |
   | `i` | 今の姿勢を、この姿勢のうしろに足す |
   | `d` | この姿勢を消す |
   | `w` | 保存する |
   | `q` | 終わる |

   `lel` の `l` は左腕です。そのあとの 2 文字で関節を選びます。

   | 略号 | 関節 |
   |---|---|
   | `sp` | 肩・前後 |
   | `sr` | 肩・左右 |
   | `sy` | 肩・ひねり |
   | `el` | ひじ |
   | `wr` | 手首・ひねり |
   | `wp` | 手首・上下 |
   | `wy` | 手首・左右 |
7. **登録を確かめる:** `pixi run clips`。姿勢の数と記録の日時が新しくなっていれば登録できています。
8. **通して動かし、チームに共有する。** 変わった `motion/clips/push_right.json` を、開発ルールどおり Issue → ブランチ → PR でマージします。

- **元に戻すとき:** `git checkout origin/main -- motion/clips/push_right.json`。または、`motion/clips/backup/` にある前の記録をコピーします。
- **違う名前で記録したとき**（例: `push_right_v2`）: `configs/g1.yaml` の `arm_clip.clips` の名前を書き換えます。

## うまくいかないとき

| 表示 | 直し方 |
|---|---|
| 有線 LAN: IP が 192.168.123.x ではありません | 2 の手順で、Mac の IP を `192.168.123.99` にする |
| 有線 LAN: en7 が見つかりません | `ifconfig` で名前を確かめ、`configs/g1.yaml` の `arm_clip.interface` を直す |
| PC1 / PC2 に届きません | LAN ケーブル、G1 の電源、ハブを確かめる |
| 頭部カメラ: 映像が届きません | PC2 で `cam_stream.py` が動いているか確かめる。`find_camera.py` でカメラの番号を確かめ直す |
| G1 とつながりません（関節の状態が届きません） | G1 の電源と LAN を確かめる。`interface` の名前が合っているか確かめる |
| G1 のモード: ダンピング / ゼロトルク | コントローラーでレギュラーモードにする（スタッフ立会い） |
| 電池 20% 以下 | 充電する。G1 はその場で立ったまま何もしません |
| 配布環境の Python がありません | `~/humanoid_hackathon_env` で `pixi install`。場所が違えば `arm_clip.env_dir` を直す |
| 腕が何かに当たったので、止めて戻りました | 机・部品・人との距離を確かめる。机が遠い・近いときは机を動かす |
| いつも左へ押し戻す（部品・ラベルが None） | 3 の手順で、検査位置・画像認識・ラベルの見本を合わせる |

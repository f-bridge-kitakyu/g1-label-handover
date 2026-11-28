# g1-label-handover

Unitree G1 ヒューマノイドロボットが **部品に貼られたラベルが正しいかを確かめ、正しければ右の人へ押し出し、間違っていれば左へ押し戻す** ハッカソンプロダクトです。

## 概要

左の人（前工程）がラベルを貼った部品がロボットの前に届きます。ロボットは頭部カメラで部品とラベルを見て、「部品とラベルの紐づけ定義」と合っているかを判定します。

- **一致** → 右の人へ押し出します。右の人が梱包します。
- **不一致** → 左へ押し戻します。左の人が貼り直します。

ロボットは部品をつかみません。手で部品を押してずらすだけです。

```mermaid
flowchart LR
    A[1. 左から部品が届く] --> B[2. 部品を認識]
    B --> C[3. ラベルを読み取る]
    C --> D{4. 紐づけ定義と<br/>一致?}
    D -- 一致 --> E[5a. 右へ押し出す]
    E --> F((人が梱包))
    D -- 不一致 --> G[5b. 左へ押し戻す]
```

| # | ステップ | 内容 | 実現方法 |
|---|----------|------|----------|
| 1 | 部品が届く | ラベル付きの部品が左から検査位置に届く | 人 |
| 2 | 部品を認識 | 部品の種類を判定する | 頭部カメラ + 物体検出 |
| 3 | ラベルを読み取る | 部品に貼られたラベルの文字を読む | 頭部カメラ + OCR |
| 4 | 照合 | 部品の種類とラベルの文字が紐づけ定義と合っているかを判定する | 紐づけ定義（設定ファイル） |
| 5a | 右へ押し出す | 一致なら右の人へ押し出す | テレオペ動作の再生（`hand_over_right`） |
| 5b | 左へ押し戻す | 不一致なら左へ押し戻す | テレオペ動作の再生（`return_left`） |
| – | 梱包 | 右の人が梱包する | 人 |

## 仕組み

- **動作はテレオペの記録を再生します。** 記録する動作は通しで 2 本です。
  - `hand_over_right`: 待機 → 部品を右へ押し出す → 待機
  - `return_left`: 待機 → 部品を左へ押し戻す → 待機
- **手は 5 指ですが、指はほぼ動かしません。** 手で部品を押すだけです。
- **照合の結果で、どちらの動作を再生するかを決めます。**
- **紐づけ定義（部品 → 正しいラベル）は設定ファイルで管理します。**
- 認識や読み取りに失敗したとき、または自信がないときは「不一致」として左へ押し戻します（仮の方針）。

### テレオペで記録する人へ（記録条件）

記録の前に、次の条件をそろえてください。条件がずれると、記録したデータが使えなくなります。

- 部品は検査位置の目印に置く
- 待機姿勢は、両腕が頭部カメラの視界に入らない姿勢にする
- どちらの動作も、待機姿勢で始まり待機姿勢で終わる
- 動作名は `hand_over_right` / `return_left`

## 進め方

テレオペのデータは後から届くため、動作の組み込みは最後に回します。それまでは動作をモックで代用し、認識・照合・結合を先に進めます。

| フェーズ | 内容 | Issue |
|---|---|---|
| 1. 準備 | 部品・ラベル一覧、記録条件、検査位置の目印、頭部カメラの確認（仮の姿勢）、部品が届いたことの検知方法、骨組み | [#2](https://github.com/f-bridge-kitakyu/g1-label-handover/issues/2) [#5](https://github.com/f-bridge-kitakyu/g1-label-handover/issues/5) [#6](https://github.com/f-bridge-kitakyu/g1-label-handover/issues/6) [#7](https://github.com/f-bridge-kitakyu/g1-label-handover/issues/7) [#8](https://github.com/f-bridge-kitakyu/g1-label-handover/issues/8) |
| 2. 部品づくり | 画像収集、照合ロジック、部品の判定と OCR | [#6](https://github.com/f-bridge-kitakyu/g1-label-handover/issues/6) [#7](https://github.com/f-bridge-kitakyu/g1-label-handover/issues/7) |
| 3. 実機なしで結合 | 画像 → 判定 → 動作の選択（動作はモック） | [#8](https://github.com/f-bridge-kitakyu/g1-label-handover/issues/8) |
| （並行）記録 | テレオペで 2 本を記録 | [#5](https://github.com/f-bridge-kitakyu/g1-label-handover/issues/5) |
| 4. 動作を組み込む | データ形式の確認、待機姿勢の確定とカメラの撮り直し、再生スクリプト、再現性テスト | [#5](https://github.com/f-bridge-kitakyu/g1-label-handover/issues/5) [#7](https://github.com/f-bridge-kitakyu/g1-label-handover/issues/7) |
| 5. 実機・デモ | 実機で通す、デモ準備 | [#8](https://github.com/f-bridge-kitakyu/g1-label-handover/issues/8) |

```mermaid
flowchart LR
    P1[1. 準備] --> P2[2. 部品づくり] --> P3[3. 実機なしで結合] --> P4[4. 動作を組み込む] --> P5[5. 実機・デモ]
    P1 -. 記録条件を渡す .-> REC[テレオペで記録]
    REC -. データが届く .-> P4
```

## 技術スタック

| 項目 | 内容 |
|------|------|
| ロボット | Unitree G1 |
| 言語 | Python 3.11 |
| 環境 | Pixi（conda-forge） |
| カメラ | G1 の頭部カメラ |
| ハンド | 5 指（指は固定し、押すだけ） |
| 部品認識 | 物体検出（YOLO）。試作は COCO で学習済みの `yolo26n.pt`（部品での学習はまだ） |
| ラベル認識 | OCR。試作は PaddleOCR で、部品の枠を切り抜いて数字を読む（エンジンは未定） |
| テレオペ記録・再生 | 未定（データが届いてから形式を確認） |

## セットアップと使い方

[Pixi](https://pixi.sh) が必要です。

```bash
git clone https://github.com/f-bridge-kitakyu/g1-label-handover.git
cd g1-label-handover
pixi install       # 初回だけ。環境は .pixi/ に作られる
```

| コマンド | 動き |
|---|---|
| `pixi run demo` | モックのシナリオ（一致 1 件・不一致 4 件）を 1 周して終了 |
| `pixi run start` | Enter で 1 個ずつ処理、`q` で終了 |
| `pixi run test` | テスト（ロボットなしで動く） |

今は認識も動作もモックです。画面には部品 1 個ごとに次のような 1 行が出て、同じ内容が `outputs/logs/` に JSONL で残ります。

```
#2 NG part=part_B label=LBL-X expected=LBL-B → return_left
```

実機で動かすときは `--real` を付けます（実機用の動作が入るまでは使えません）。

### 画像で試す（YOLO + PaddleOCR）

保存した画像で、本物の部品認識とラベル読み取りを試せます（動作はモックのまま）。重いパッケージは `vision` 環境だけに入ります（osx-arm64 / linux-64）。

```bash
pixi run -e vision samples   # サンプル画像を data/samples/ に作る
pixi run -e vision images    # data/samples/ の画像を 1 枚ずつ判定する
```

1. YOLO が部品を探し、class_id と枠（BBox）を出す。紐づけ定義にある class_id だけを探す（人などは無視する）
2. 部品の枠で画像を切り抜き、PaddleOCR で数字を読む。いちばん大きく写っている数字をラベルとする
3. 紐づけ定義（[configs/label_map_coco.yaml](configs/label_map_coco.yaml)、`class_id: "数字"`）と照合し、一致なら右・不一致なら左

```
[images] ok_12.jpg
#4 OK part=5 label=12 expected=12 → hand_over_right
```

設定は [configs/images.yaml](configs/images.yaml) にあります。初回はモデルが `weights/` にダウンロードされます。今は部品で学習していないので、COCO のクラス（5 = バスなど）を部品の代わりにしています。

## 構成

```
main.py          # CLI。設定を読んで部品を作り、pipeline に渡す
pipeline.py      # 撮影 → 部品認識 → ラベル読み取り → 照合 → 動作再生
camera/          # カメラ（モック、保存した画像）
perception/      # 部品認識（モック、YOLO）・ラベル読み取り（モック、PaddleOCR）
verification/    # 照合
motion/          # 動作の再生（今はモック）
configs/         # 設定（default.yaml、images.yaml）と紐づけ定義（label_map.yaml、label_map_coco.yaml）
scripts/         # サンプル画像を作るスクリプト
tests/
```

本物の実装を足すときは、各フォルダにファイルを追加し、`main.py` の `build_*()` に分岐を 1 つ足して、`configs/default.yaml` で選びます。

## 安全について

- 左右の作業者はロボットの手が届く範囲にいます。実機の G1 を動かす前に、両隣の作業者に声をかけ、非常停止（リモコン）をすぐ使えることを必ず確認してください。
- ロボットは右の作業者に向けて部品を押し出します。押し出す距離と速度は抑えてください。
- 新しい動作は、まず低速で試してください。

## 開発ルール

- Issue を立て、作業を始めるときにブランチを切ります（`feature/<issue番号>-<内容>`）
- コミットメッセージ: `#<issue番号> <type>:<内容>`（例: `#6 add:label_map_config`）
- PR 本文の先頭に `Closes #<issue番号>` を書きます

詳しくは [CLAUDE.md](CLAUDE.md) を参照してください。

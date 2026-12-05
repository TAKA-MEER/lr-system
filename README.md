# LR-system

-**お立会試験 議事録システム**-

工場でのお立会試験の音声をリアルタイムで文字起こしし、試験終了後すぐにAIが議事録を自動生成するシステムです。  
すべての処理はローカルで完結し、外部ネットワークへのデータ送信は行いません。

---

## 目次

**使い方（前半）**

1. [動作環境](#1-動作環境)
2. [初回セットアップ](#2-初回セットアップ)
3. [試験前の準備](#3-試験前の準備)
4. [試験当日の操作手順](#4-試験当日の操作手順)
5. [議事録の生成とダウンロード](#5-議事録の生成とダウンロード)
6. [設定の変更](#6-設定の変更)
7. [よくあるトラブル](#7-よくあるトラブル)

**技術詳細（後半）**

8. [システム構成](#8-システム構成)
9. [音声処理パイプライン](#9-音声処理パイプライン)
10. [話者判定ロジック](#10-話者判定ロジック)
11. [LLM処理パイプライン](#11-llm処理パイプライン)
12. [VRAM管理](#12-vram管理)
13. [WebSocket通信プロトコル](#13-websocket通信プロトコル)
14. [ファイル構成と各ファイルの役割](#14-ファイル構成と各ファイルの役割)
15. [議事録フォーマットの変更方法](#15-議事録フォーマットの変更方法)
16. [ログの見方と問題診断](#16-ログの見方と問題診断)
17. [既知の制限事項](#17-既知の制限事項)
18. [ライセンス・クレジット](#18-ライセンスクレジット)

---

# 使い方

---

## 1. 動作環境

| 項目 | 要件 |
|------|------|
| OS | Windows 10/11 |
| GPU | VRAM 8GB以上 |
| RAM | 16GB以上推奨（WSL2に12GB割り当て） |
| ストレージ | 20GB以上の空き（モデルファイル込み） |
| ソフトウェア | Docker Desktop（WSL2バックエンド）、NVIDIAドライバー最新版 |
| ブラウザ | Google Chrome / Microsoft Edge（最新版） |

---

## 2. 初回セットアップ

> **普段の起動・停止はダブルクリックだけです**
>
> | 操作 | ファイル |
> |------|----------|
> | 起動 | フォルダ直下の **`起動.bat`** をダブルクリック |
> | 停止 | フォルダ直下の **`停止.bat`** をダブルクリック |
>
> `起動.bat` は次の処理を自動で行い、完了するとブラウザで `http://localhost:8000` を開きます。
> 1. Docker Desktop が起動していなければ起動する
> 2. `.wslconfig`(WSL2のメモリ設定)が無ければ作成する
> 3. コンテナを起動する(初回はビルド)
> 4. AIモデル(`qwen3.5:9b`)が無ければダウンロードする
> 5. 文字起こしモデルの読み込み完了を待つ(初回はダウンロード)
>
> 黒い画面に赤い「✖」が出た場合は、表示されたメッセージと[7. よくあるトラブル](#7-よくあるトラブル)を確認してください。

### 2-1. 事前に必要なもの(PCごとに1回だけ)

- [Docker Desktop](https://www.docker.com/products/docker-desktop/) をインストールする(WSL2バックエンド)
- NVIDIAドライバーを最新版にする

Docker Desktop の Settings で以下を確認します。

- Settings → General → 「Use the WSL 2 based engine」が有効
- Settings → Resources → WSL Integration → 使用するディストリビューションが有効

### 2-2. 初回起動

インターネットに接続した状態で **`起動.bat` をダブルクリック**します。

初回は以下のダウンロードがあるため、合計で30分〜1時間程度かかります。完了後はオフラインでも動作します。

| ダウンロード対象 | サイズ | 保存先 |
|------------------|--------|--------|
| アプリのコンテナ(CUDA・Pythonパッケージ) | 数GB | Dockerイメージ |
| AIモデル `qwen3.5:9b` | 約6.6GB | Dockerボリューム `ollama-data` |
| 文字起こしモデル faster-whisper large-v3 | 約3GB | `./models`(Git管理外) |

途中で回線が切れた場合は、もう一度 `起動.bat` を実行すると続きから再開します。
2回目以降はローカルのモデルだけを読み、1分程度で起動します。

`起動.bat` が作成した `.wslconfig`(`C:\Users\<ユーザー名>\.wslconfig`、メモリ12GB)は、PCを再起動すると反映されます。

### 2-3. コマンドで起動する場合(開発者向け)

```powershell
docker compose up -d --build
docker exec minutes-ollama ollama pull qwen3.5:9b   # 初回のみ
docker compose logs -f minutes-app                   # 「Application startup complete.」で起動完了
```

ブラウザで `http://localhost:8000` を開きます。停止は `docker compose stop` です。

---

## 3. 試験前の準備

### 3-1. マイクの接続

試験開始前に以下を確認します。

- BTイヤホンを Bluetooth でペアリングする
- Windowsの「サウンドの設定」→「入力」でBTイヤホンが録音デバイスとして表示されていることを確認する
- BTイヤホンが表示されない場合は、いったん切断して再ペアリングする（通話モード/HFPモードで接続されることを確認）

### 3-2. 2つのウィンドウを開く

| ウィンドウ | URL | 役割 |
|-----------|-----|------|
| メイン（Window 1） | `http://localhost:8000` | 内蔵マイクの録音・文字起こし表示・議事録生成 |
| BTウィンドウ（Window 2） | メイン画面の「BTウィンドウを開く」ボタンで開く | BTイヤホンの録音のみ |

> **重要**  
> 必ずメイン画面の「BTウィンドウを開く」ボタンを使って開いてください。  
> セッションIDが自動で引き継がれます。

### 3-3. マイクの選択

**メイン画面（Window 1）**

1. 「マイク一覧を取得」ボタンを押す
2. ブラウザのマイク許可ダイアログで「許可」を選ぶ
3. PC内蔵マイクをドロップダウンから選択する

**BTウィンドウ（Window 2）**

1. 「マイク一覧を取得」ボタンを押す
2. BTイヤホンをドロップダウンから選択する

### 3-4. 試験情報の入力

メイン画面のサイドバーに以下を入力します。

- **試験名**：例「〇〇装置 第1回お立会試験」
- **場所**：例「第1試験室」
- **相手方参加者**：カンマ区切りで入力（例「山田 太郎, 鈴木 一郎」）
- **自社参加者**：カンマ区切りで入力

---

## 4. 試験当日の操作手順

```
① BTウィンドウ（Window 2）で「録音開始」を押す

② メイン画面（Window 1）で「録音開始」を押す

③ 試験を実施する
   → 文字起こしが画面右側にリアルタイムで表示される

④ 試験終了後、両方のウィンドウで「停止」を押す
```

### 話者ラベルの見方

| ラベル | 色 | 意味 |
|--------|------|------|
| our_side | 青 | 自社（BTイヤホンを装着した試験員の発言） |
| client | オレンジ | 相手方の発言 |

### 話者判定について

話者判定は、BTマイクの音声から閾値を自動で決めて行います(`speaker.method: adaptive`、[10章](#10-話者判定ロジック))。
通常は調整不要です。サイドバーの「BTマイク 音量閾値」スライダーは旧方式(`speaker.method: legacy`)でのみ有効です。

- BTイヤホンを付けていない自社側の人の発言は client と判定されます。自社側で発言する人は全員BTイヤホンを付けてください。

### 休憩・中断をはさむ場合

「停止」→「録音開始」で録音を再開すると、これまでの文字起こしに続けて記録するか確認されます。
「OK」で続きから、「キャンセル」でこれまでの文字起こしを消去して新しい試験として録音します。
BT画面の「録音開始」は文字起こしを消去しません。録音中は議事録を生成できません(両方の画面で停止してから生成します)。

---

## 5. 議事録の生成とダウンロード

1. 「停止」ボタンで録音を終了する
2. メイン画面下部の切り替えで出力形式（Excel / Word）を選ぶ（初期値はExcel。最後に選んだ形式をブラウザが覚えています）
3. 「📄 議事録を生成」ボタンを押す
4. 生成中はボタン横に進捗が表示される（LLM処理で2〜5分かかる場合があります）
5. 完了後「⬇ ダウンロード」ボタンが有効になる
6. ボタンを押すと、選んだ形式の `.xlsx`（Excel）または `.docx`（Word）ファイルがダウンロードされる

※ 形式を変えて出し直す場合は、もう一度「議事録を生成」を押してください（LLM処理をやり直します）。

生成されたファイルはコンテナ内の `/output/` フォルダにも保存されます。  
ホスト側では `minutes-system/output/` から直接取得することもできます。

---

## 6. 設定の変更

`app/config/settings.yaml` を編集し、コンテナを再起動すると反映されます。

```yaml
stt:
  model_size: large-v3        # large-v3（高精度）/ medium（高速）/ small（最速）
  chunk_seconds: 5            # 文字起こしの処理間隔（秒）
  vad_enabled: false          # VADフィルター（falseで無効化）
  vad_threshold: 0.05         # VAD閾値

speaker:
  method: adaptive            # adaptive(自動閾値・既定) / legacy(旧方式)
  bt_rms_threshold: 800       # legacy方式の閾値

llm:
  model: qwen3.5:9b           # 使用するLLMモデル
  chunk_chars: 6000           # LLMに一度に渡すテキストの長さ
  prog_merge: true            # Stage2の前にプログラムで同じ協議事項を名寄せする
  temperature: 0.2            # 低めに設定しJSON出力の解析失敗を減らす
  stage2_max_tokens: 8192     # 最終議事録の出力上限
  structured_output: true     # 出力をJSONスキーマで制約する
  num_gpu: 99                 # モデル全体をGPUに載せる(生成が約3倍速い)
```

設定変更後の再起動：

```powershell
docker compose restart minutes-app
```

---

## 7. よくあるトラブル

### 起動しない / コンテナがすぐ終了する

```powershell
# ログを確認する
docker compose logs minutes-app
docker compose logs minutes-ollama
```

`起動.bat` でアプリが起動途中で停止すると、インターネット接続を確認したうえで「再ビルドしますか? (Y/N)」と尋ねます。
`Y` を入力するとアプリのイメージを作り直して(数分〜30分)、もう一度起動を待ちます。
`requirements.txt` を変更した後に `ModuleNotFoundError` が出る場合はこれで直ります。
インターネットにつながっていないときは尋ねずに終了するので、接続してから実行し直してください。
コマンドで再ビルドする場合は `docker compose up -d --build minutes-app` を実行します。

`huggingface_hub.errors.LocalEntryNotFoundError: Cannot find an appropriate cached snapshot folder ...` が出る場合：
文字起こしモデルが `./models` に無く、ダウンロードもできない状態です。インターネットに接続した状態で起動し直してください
（環境変数 `HF_HUB_OFFLINE=1` を設定している場合は外してください）。

GPUが認識されていない場合：

```powershell
# ホストでGPUが見えているか確認
docker run --rm --gpus all nvidia/cuda:12.1.0-base-ubuntu22.04 nvidia-smi
```

### マイクが1件しか表示されない

BTイヤホンが録音デバイスとして認識されていません。

1. タスクバーの🔊を右クリック →「サウンドの設定」
2. 「入力」セクションにBTイヤホンが表示されているか確認
3. 表示されていない場合はBTイヤホンを切断→再ペアリング

### 文字起こしが空になる / 精度が低い

- マイクがPCから離れすぎていないか確認する
- 設定を変更する場合は `docker compose restart minutes-app` で反映する
- VADを有効にしている場合は `vad_threshold` を下げるか、`vad_enabled: false` で無効化する
- モデルを `large-v3` に設定しているか確認する（`medium` や `small` は精度が下がる）

### 議事録生成でエラーが出る

- Ollamaが起動しているか確認する：`docker compose logs minutes-ollama`
- VRAMが足りない可能性：ブラウザをリロードしてコンテナを再起動する

### 生成された議事録の内容がおかしい

`app/llm/prompts.py` の Stage 1 / Stage 2 プロンプトを調整してください。  
詳細は[LLM処理パイプライン](#11-llm処理パイプライン)を参照してください。

---

---

# 技術詳細

---

## 8. システム構成

### コンテナ構成

```
Windows ホスト
│
├── Docker コンテナ: minutes-app  (port 8000)
│   ├── FastAPI（WebサーバーおよびWebSocket）
│   ├── faster-whisper（音声文字起こし）
│   └── 議事録生成ロジック
│
├── Docker コンテナ: minutes-ollama  (port 11434)
│   └── Ollama（LLM APIサーバー）
│
├── ボリューム: ./output    → 生成済み議事録
├── ボリューム: ./models    → HuggingFaceモデルキャッシュ
└── ボリューム: ollama-data → Ollamaモデルキャッシュ
```

2コンテナを分離している理由は VRAM の逐次管理のためです。  
STT（文字起こし）と LLM は同時にVRAMに乗らないため、処理が終わったモデルを解放してから次のモデルをロードします。

### ネットワーク

```
ブラウザ（Windows）
  ↕ HTTP/WebSocket  port 8000
minutes-app コンテナ
  ↕ HTTP  port 11434
minutes-ollama コンテナ
```

両コンテナは Docker 内部ネットワーク（`minutes-system_default`）で通信します。  
Ollamaの 11434 ポートはホストにも公開されていますが、外部からのアクセスが不要な場合は  
`docker-compose.yml` の `ports` を `expose` に変更してください。

---

## 9. 音声処理パイプライン

### 音声の流れ

```
ブラウザ（MediaRecorder）
  │  WebM/Opus  5秒チャンク
  │  WebSocket バイナリフレーム
  ↓
app/api/websocket.py  （受信）
  ↓
app/stt/transcriber.py
  │  ffmpeg（WebM → 16kHz モノラル WAV）
  ↓
faster-whisper large-v3
  │  VADフィルター → 文字起こし
  ↓
WebSocket テキストフレーム（JSON）
  ↓
ブラウザ（画面に表示）
```

### MediaRecorder の設定

`index.html` 内で以下のように設定されています。

```javascript
const recorder = new MediaRecorder(stream, {
    mimeType: 'audio/webm;codecs=opus'
});
recorder.start(5000); // 5000ms = 5秒ごとにチャンクを送信
```

5秒ごとにブラウザが音声データ（WebMブロブ）を生成し、WebSocket経由でサーバーに送信します。  
この間隔は `index.html` の `recorder.start(5000)` の数値で変更できます。  
短くするとリアルタイム性が上がりますが、文字起こしの精度が下がります。

### ffmpeg による変換

faster-whisper は WAV（PCM）形式を要求します。  
ブラウザから送られてくる WebM/Opus を ffmpeg でリアルタイム変換します(`stt/transcriber.py` の `StreamDecoder`)。

WebSocket接続(BT・内蔵マイク)ごとに ffmpeg を1つ起動し続け、届いた5秒チャンクを順に標準入力へ流し込み、
標準出力から 16kHz モノラルの PCM を受け取ります。MediaRecorder の5秒チャンクは WebM の区切り(Cluster)と
揃っていないため、チャンクごとに別々に変換すると一部のチャンクが変換に失敗して5秒が丸ごと消えたり、
境目の音声が欠けたりします(実機で約3%のチャンクが失敗)。続けて流し込めば区切りに関係なく欠けずに変換でき、
変換できた音声の長さを積み上げた時刻で BT と内蔵マイクの音声を対応付けられます。

### VAD（音声区間検出）フィルター

工場ノイズ対策として faster-whisper 内蔵の Silero-VAD を使用します。
ただし、スピーカー出力をマイクで再度拾う構成ではVADが無音と誤判定するため、現在は無効化（`vad_enabled: false`）が推奨設定です。

```yaml
# settings.yaml
stt:
  vad_enabled: false           # false でVADを完全に無効化
  vad_threshold: 0.05          # 無効化時の値（影響なし）
  vad_min_silence_ms: 300      # この時間以上の無音を区切りとみなす
  vad_speech_pad_ms: 300       # 発話区間の前後にパディングを追加
```

VADを有効にする場合は `vad_enabled: true` に変更し、`vad_threshold` を調整します。
工場ノイズが大きい場合は `vad_threshold` を `0.4`〜`0.5` に上げると
ノイズを音声と誤認識しにくくなります。

---

## 10. 話者判定ロジック

### 基本原理

BTイヤホン(自社側が装着)のマイクで装着者が話している時間帯の発言を our_side、それ以外を client とします。

### adaptive方式(既定、`app/stt/speaker.py`)

1. BTマイクの音声を50msのフレームに分け、各フレームの音量(dB)を記録する
2. 直近60秒のフレーム音量の分布から、閾値を自動で決める
   (雑音の床=下位20% +6dB 以上、かつ発話の大きさ=上位2% から16dB以内)
3. 内蔵マイクの文字起こしは、Whisperのセグメント(時刻付き)ごとに、同じ時間帯のBTフレームのうち
   閾値を超えた割合が0.3を超えれば our_side とする。1つの5秒チャンクに両者の発言があれば、話者ごとに分けて記録する

時刻はサーバーの受信時刻ではなく「音声としての時刻」で扱います(各接続の最初のチャンクの受信時刻からその長さを引いた
時刻を起点に、チャンクの長さを積み上げる)。内蔵マイクの区間に対応するBT音声がまだ届いていなければ、最大6秒待ってから
判定します(このため文字起こしの表示が数秒遅れます)。

判定器はセッションごとに持ちます。BTが切断された後の区間は client になります。

第2期評価試験(`testing/CHANGELOG.md`)では、BT非装着者の発言を除いた正解率が 0.80〜0.92(旧方式)から
0.88〜0.99 に改善し、装着者の声量・BT側の雑音・相手方の声の漏れ込み(−15dBまで)に左右されなくなりました。

### legacy方式(旧方式)

5秒チャンク全体のRMSが `speaker.bt_rms_threshold` を超えれば our_side とします。装着者が5秒の一部しか話していないと
RMSが小さくなり、声が10dB小さいだけで全件 client になるなど、マイク感度・声量に強く依存します。

## 11. LLM処理パイプライン

### 2段階処理の概要

文字起こし全文を一度にLLMに渡すとコンテキスト長を超えるため、2段階で処理します。

```
【Stage 1】チャンク分割 → 各チャンクから要点JSON抽出
  全文字起こし（N行）
    ↓ chunker.py（6000文字ごとに分割）
  チャンク1, チャンク2, ... チャンクN
    ↓ LLM × N回（並列ではなく順次）
  要点JSON 1, 要点JSON 2, ... 要点JSON N

【名寄せ】同じ協議事項をプログラムでまとめる（postprocess/merge.py）
  話題名を正規化し、一方が他方を含む・共通部分が長い話題を同じ協議事項とみなす
  （A盤/B盤のように英数字の識別子が違うものは別扱い）。状態は時系列で後の記述を採用。
  対応内容（アクション）は、ほぼ同じ文だけをまとめる

【Stage 2】最終議事録JSON生成
  名寄せ済みの要点JSON
    ↓ LLM × 1回（JSONスキーマで出力を制約。失敗時は1回やり直し、それでも失敗したらStage1の結果を話題名で統合した議事録を出力する）
  最終議事録JSON
    ↓ formatter.py
  議事録.xlsx
```

### Stage 1 出力フォーマット（要点JSON）

```json
{
  "discussions": [
    {
      "topic": "測定値の余裕度について",
      "client_request": "測定値が仕様上限に近いため余裕を持たせてほしい",
      "our_response": "承認。次回試験までに±5%のマージンを設ける",
      "status": "合意済み"
    }
  ],
  "action_items": [
    {
      "content": "マージン設定の変更",
      "owner": "our_side",
      "deadline": "2025年3月末"
    }
  ]
}
```

### Stage 2 出力フォーマット（最終議事録JSON）

```json
{
  "trial_name": "〇〇装置 第1回お立会試験",
  "date": "2025年03月15日",
  "location": "第1試験室",
  "attendees": {
    "client": ["山田 太郎", "鈴木 一郎"],
    "our_side": ["田中 花子"]
  },
  "discussions": [ ... ],
  "action_items": [ ... ]
}
```

### プロンプトの調整

プロンプトは `app/llm/prompts.py` に定義されています。  
議事録の内容が期待どおりにならない場合はここを修正します。

主な調整ポイント：

```python
# Stage1プロンプト（抽出精度の改善）
# 「status」の判定基準を明示する例
"""
statusの判定基準:
- 合意済み: 双方が明示的に同意した
- 継続協議: 次回以降も議論が必要
- 保留: 決定を保留した・情報収集中
"""

# Stage2プロンプト（統合精度の改善）
# 試験の種類が固定されている場合は事前定義を追加できる
"""
この試験は以下の項目を確認する試験です:
- 外観検査
- 寸法確認
- 動作試験
上記項目に関する協議を優先的に抽出してください。
"""
```

---

## 12. VRAM管理

VRAM 8GB程度のGPUを前提とし、STT と LLM を同時にはロードしない設計にしています。  
以下の順序で逐次管理しています（`app/api/routes.py` の `generate_minutes` / `session_reset` で実装）。

```
試験中（録音中）
  └─ faster-whisper large-v3 が常駐（実測 ~1.8GB使用）
  └─ Ollama はモデル未ロード状態

「議事録を生成」ボタン押下
  └─ 1. request.app.state.transcriber.unload() でSTTモデルをメモリから削除
  └─      （内部で torch.cuda.empty_cache() も実行）
  └─ 2. Ollama へ HTTP リクエスト（Ollamaが qwen3.5:9b をロード ~6.6GB）
  └─ 3. LLM処理（Stage1 × N + Stage2 × 1）
  └─ 4. 処理完了後、Ollama はモデルを保持（次回生成が速くなる）

次回録音開始時（session/reset時）
  └─ 1. OllamaClient.unload_model() で明示的にアンロードを指示（keep_alive=0）
  └─ 2. request.app.state.transcriber.load() でSTTを再ロード（未ロード時のみ）
```

STTとLLMが同時にVRAMへ乗る瞬間を作らないよう、必ず「片方を解放してからもう片方をロードする」順序を守っています。  
実測では、生成中のVRAM使用量は約6GB前後（残り2GB程度）に収まります。

### VRAM使用量の確認

```powershell
# Windows ホストで実行
nvidia-smi
# または Docker コンテナ内で
docker exec minutes-app nvidia-smi
```

### VRAM不足エラーが出る場合

ROS2などほかのDockerコンテナが VRAM を消費している可能性があります。

```powershell
# 他のコンテナのGPU使用状況を確認
nvidia-smi

# minutes-system 以外のコンテナを停止
docker stop <コンテナ名>
```

---

## 13. WebSocket通信プロトコル

### エンドポイント

| エンドポイント | 方向 | 説明 |
|---|---|---|
| `/ws/audio/bt?session_id=xxx` | 双方向 | BTイヤホンの音声ストリーム |
| `/ws/audio/internal?session_id=xxx` | 双方向 | 内蔵マイクの音声ストリーム・文字起こし受信 |

### メッセージ形式

**ブラウザ → サーバー（バイナリ）**

```
WebM/Opus 形式のバイト列（MediaRecorderのチャンク）
5秒ごとに送信
```

**サーバー → ブラウザ（テキスト JSON）**

```jsonc
// 文字起こし結果（internal エンドポイント）
{
  "type": "transcript",
  "speaker": "our_side",       // "our_side" | "client"
  "text": "測定値は規格内です",
  "timestamp": 1710000015.234
}

// RMS値（bt エンドポイント）
{
  "type": "rms",
  "value": 1240.5
}
```

### セッションID

セッションIDはブラウザ側で生成されるランダム文字列（7文字）です。  
メイン画面を開いたときに自動生成され、URLに付与されます。  
「BTウィンドウを開く」ボタンを使うと同じセッションIDが引き継がれます。

```
http://localhost:8000/?session=a3f9b2c
                               ↑ これがセッションID
http://localhost:8000/?role=bt&session=a3f9b2c
                                        ↑ 同じIDをBTウィンドウに渡す
```

セッションデータはコンテナのメモリ上に保持されます。  
コンテナを再起動するとセッションデータは消えます。

---

## 14. ファイル構成と各ファイルの役割

```
minutes-system/
├── 起動.bat                   ダブルクリックで起動(scripts/start.ps1 を実行)
├── 停止.bat                   ダブルクリックで停止(scripts/stop.ps1 を実行)
├── scripts/                   起動・停止の処理本体
├── docker-compose.yml         コンテナ定義・GPU設定・ボリュームマウント
├── .env.example               環境変数サンプル（HF_TOKENなど）
│
├── app/
│   ├── Dockerfile             Ubuntu22.04 + CUDA + Python + ffmpeg
│   ├── requirements.txt       Pythonパッケージ一覧
│   ├── main.py                FastAPIアプリ起動・STTモデル初期化
│   │
│   ├── config/
│   │   └── settings.yaml      モデル名・閾値・チャンク設定
│   │
│   ├── api/
│   │   ├── websocket.py       WebSocketエンドポイント・セッション管理
│   │   └── routes.py          REST API（生成・DL・メタ情報登録）
│   │
│   ├── stt/
│   │   ├── transcriber.py     faster-whisper ラッパー・ffmpeg変換(接続ごとに常駐)
│   │   ├── speaker.py         BTマイクRMSによる話者判定
│   │   └── ebml_utils.py      WebMの要素解析(現在アプリ本体では未使用)
│   │
│   ├── llm/
│   │   ├── client.py          Ollama HTTP クライアント
│   │   ├── pipeline.py        Stage1/Stage2 の議事録生成処理(試験からも直接呼ぶ)
│   │   └── prompts.py         Stage1/Stage2 プロンプトテンプレート
│   │
│   ├── postprocess/
│   │   ├── chunker.py         文字起こしテキストの分割
│   │   ├── formatter.py       議事録JSON → xlsx(Excel) 変換
│   │   └── formatter_docx.py  議事録JSON → docx(Word) 変換
│   │                          ★社内テンプレートへの差し替えはここ
│   │
│   └── static/
│       └── index.html         ブラウザUI（録音・表示・生成）
│
├── ollama/
│   ├── Dockerfile             ollama/ollamaベースイメージ
│   └── entrypoint.sh          (現在のdocker-compose.ymlでは未使用。モデル取得は起動.batが行う)
│
├── output/                    生成済み議事録の保存先（ホストと共有）
└── models/                    HuggingFaceキャッシュ（将来のモデル追加用）
```

---

## 15. 議事録フォーマットの変更方法

現在は `formatter.py` に一般的なフォーマットが実装されています。  
社内テンプレートが決まったら以下の2つを変更します。

### パターンA：Excelテンプレートファイルを使う場合

```python
# formatter.py を以下のように変更する

from openpyxl import load_workbook

def generate_xlsx(minutes: dict, output_path: str):
    # テンプレートを読み込む
    wb = load_workbook("postprocess/template.xlsx")
    ws = wb.active

    # テンプレート内の決まったセルに値を書き込む
    ws["B3"] = minutes.get("trial_name", "")
    # ... 他のフィールドも同様

    wb.save(output_path)
```

### パターンB：フォーマットをコードで定義する場合

`formatter.py` の `generate_xlsx` 関数を直接編集します。  
テーブルの列構成・見出しの文言・フォントサイズなどはすべてコードで制御されています。

変更が必要な主な箇所：

```python
# 基本情報テーブルの行定義（formatter.py 内）
info_rows = [
    ("試験名",   minutes.get("trial_name", "")),
    ("日時",     minutes.get("date", "")),
    ("場所",     minutes.get("location", "")),
    ("参加者",   f"相手方: {client_names}\n自社: {our_names}"),
    # ← ここに行を追加できる（例：「文書番号」「改訂番号」など）
]

# 協議事項テーブルの列定義
headers = ["No", "議題", "相手方 要望・確認事項", "自社 回答・対応", "状態"]
# ← 列名・列数を変更できる
```

---

## 16. ログの見方と問題診断

### ログの表示方法

```powershell
# 全ログをリアルタイムで表示
docker compose logs -f

# app コンテナのみ
docker compose logs -f minutes-app

# 直近100行のみ
docker compose logs --tail=100 minutes-app
```

### 主なログメッセージと意味

| ログメッセージ | 意味 |
|---|---|---|
| `STTモデルの初期化完了` | faster-whisperが正常にGPUにロードされた |
| `新規セッション: a3f9b2c` | ブラウザが初めてWebSocketに接続した |
| `[BT] 接続: a3f9b2c` | BTウィンドウが接続された |
| `[Internal] 接続: a3f9b2c` | メインウィンドウが接続された |
| `[BT] RMS=1240.0` | BTマイクの音量値（INFO レベル）|
| `話者判定: maxRMS=... → our_side` | 話者判定結果 |
| `[our_side] 測定値は...` | 文字起こし結果と話者ラベル |
| `Stage1 [1/3] 完了` | LLMのチャンク処理進捗 |
| `xlsx 生成完了` | 議事録ファイルが正常に生成された |
| `ffmpeg stderr: ...` | 音声変換の警告（多少のエラーは正常）|

### DEBUGログを有効にする方法

`app/main.py` の `logging.basicConfig` を変更します。

```python
logging.basicConfig(level=logging.DEBUG, ...)
```

または `docker-compose.yml` に環境変数を追加します。

```yaml
environment:
  - LOG_LEVEL=DEBUG
```

### よくあるエラーとその対処

| エラー | 原因 | 対処 |
|---|---|---|
| `CUDA out of memory` | VRAMが不足している | 他のGPU使用プロセスを終了してコンテナを再起動 |
| `ffmpeg stderr: Invalid data found` | ブラウザから不正な音声データが送られてきた | 通常は自動回復。続く場合はブラウザをリロード |
| `Connection refused` (Ollama) | Ollamaコンテナが未起動 | `docker compose up minutes-ollama` |
| `JSONDecodeError` | LLMがJSON以外を返した | プロンプトの末尾に「JSONのみ出力」の指示を強化する |
| `WebSocket切断` | 録音中にPCがスリープした | スリープ設定を無効にして再録音 |

---

## 17. 既知の制限事項

合成音声による検証(`testing/`、詳細は `testing/CHANGELOG.md` の「第2期評価試験」)で判明している、現時点の制限事項です。

- **実音声・実際の工場ではまだ検証していない**：騒音・残響・BTの漏れ込み等はデジタルで模擬した。合成音声は人の声より明瞭なため、実音声では精度が下がる可能性が高い。実運用機(ノートPC)での確認も未実施。
- **残響と強い騒音に弱い**：文字誤り率は騒音 SNR 5dB で約0.24、残響1.5秒で約0.35、残響1.5秒+騒音15dBで約0.5。広い試験場ではマイクを話者の近くに置く、指向性マイクを使うなどの対策が必要。
- **BTイヤホンを付けていない自社側の発言は client と判定される**：自社側で発言する人は全員BTイヤホンを付ける。
- **同じ名前の別の試験項目は1件にまとめられることがある**：長時間試験で同じ協議事項が重複しないよう、話題名が似ているものをプログラムで名寄せしている。そのため、同じ機器の「油温上昇」と「巻線温度上昇」を別々に協議した場合などは、1件の協議事項にまとめられる可能性がある(A盤/B盤、1号機/2号機のように英数字で区別できるものは別扱い)。
- **状態が途中で変わる協議(撤回・再協議)は、生成のたびに結果がばらつくことがある**。
- **議事録生成時のVRAM**：`llm.num_gpu: 99` でモデル全体をGPUに載せる(約6.1GB)。画面表示などで空きが足りない場合は自動で一部をCPUに逃がして再試行するが、その場合の生成時間は約3倍になる。
- **Whisperへの専門用語のヒント(`stt.initial_prompt`)は精度を下げた**ため、既定では使っていない。

---

## 18. ライセンス・クレジット

本番のLRシステム（`app/`配下）自体は音声合成を行わないためVOICEVOXを使用しないが、
`testing/`配下のお立会試験シミュレーション（台本の読み上げによる検証用音声の生成）では
[VOICEVOX](https://voicevox.hiroshiba.jp/)を利用している。VOICEVOXソフトウェア利用規約
により、生成音声を利用する際はクレジット表記および各音声ライブラリ（キャラクター）ごとの
利用規約の遵守が必要。使用キャラクター・クレジット表記・利用規約URL・利用条件（企業利用時
の事前確認要否等）の詳細は [`testing/CREDITS.md`](testing/CREDITS.md) を参照。

# AVAP システム仕様書

**バージョン**: v0.9.0
**最終更新**: 2026-03-27

---

## 1. システム概要

AVAP（Antigravity Video Automation Pipeline）は、YouTube Shorts 向け縦型動画（1080×1920）を半自動生成するフルスタック Web アプリケーション。

ユーザーがテーマを入力するだけで AI が台本を生成し、フリー素材の収集・ナレーション音声生成・BGM/SE合成・動画合成までを自動化する。最終仕上げはユーザーが DaVinci Resolve 等で行う **Human-in-the-loop** 型ワークフローを採用。

---

## 2. アーキテクチャ

### 2.1 全体構成

```
[ブラウザ (Vercel)]
       │  HTTPS (Cloudflare Tunnel)
[FastAPI バックエンド (自宅ミニPC / Ubuntu)]
       ├── CollectorAgent  ← Pexels / Unsplash / Pixabay
       ├── NarratorEngine  ← VOICEVOX (Docker) / gTTS
       └── EditorEngine    ← MoviePy / FFmpeg / Pillow
```

### 2.2 ディレクトリ構成

```
WH_Youtube/
├── server/                  # FastAPI バックエンド
│   ├── app.py               # アプリケーションエントリーポイント
│   ├── routers/
│   │   ├── video.py         # 動画生成・素材収集 API
│   │   ├── script.py        # 台本生成 API
│   │   ├── chat.py          # Gemini チャット API
│   │   ├── upload.py        # 手動アップロード API
│   │   └── projects.py      # プロジェクト履歴 CRUD
│   └── services/
│       ├── pipeline.py      # パイプライン制御ロジック
│       └── jobs.py          # バックグラウンドジョブ管理（インメモリ）
├── src/                     # コアパイプラインモジュール
│   ├── agents/
│   │   ├── planner.py       # PlannerAgent（Gemini で台本生成）
│   │   └── collector.py     # CollectorAgent（素材収集）
│   └── engine/
│       ├── narrator.py      # NarratorEngine（TTS 音声生成）
│       └── editor.py        # EditorEngine（動画合成）
├── frontend/                # React (Vite) フロントエンド
│   └── src/
│       ├── App.jsx          # 4ステップウィザード
│       ├── api.js           # API クライアント関数群
│       └── components/
│           ├── ChatPanel.jsx       # Step 1: 企画・台本生成
│           ├── ScriptEditor.jsx    # Step 2: 台本編集
│           ├── AssetPreview.jsx    # Step 3: 素材確認
│           ├── VideoPreview.jsx    # Step 4: 動画生成・プレビュー
│           └── ProjectList.jsx     # 履歴一覧
└── workspace/
    ├── assets/              # グローバル素材（BGM・SE・overlays）
    └── projects/<slug>/     # プロジェクトごとのデータ
        ├── script.json
        ├── assets/          # 収集した画像・動画・メタデータ
        ├── narration/       # 生成した音声ファイル
        └── outputs/         # 最終動画 (final.mp4)
```

---

## 3. ユーザーフロー（4ステップウィザード）

```
Step 1 企画       Step 2 台本編集     Step 3 素材確認      Step 4 プレビュー
─────────────    ───────────────    ──────────────────    ──────────────────
テーマ入力        各シーン編集        素材収集実行           動画生成実行
Geminiチャット    ナレーション         サムネイル確認          ポーリング待機
台本生成          BGM/SE選択          再取得・差し替え         動画プレビュー
                  Kling AI用          手動アップロード          ダウンロード
                  プロンプト確認        確定                    投稿用メタデータ
```

---

## 4. API 仕様

### 4.1 エンドポイント一覧

| メソッド | パス | 概要 |
|---------|------|------|
| POST | `/api/chat` | Gemini とのチャット |
| POST | `/api/generate_script` | 台本生成（Gemini） |
| GET | `/api/genres` | ジャンル一覧取得 |
| POST | `/api/collect_assets` | 全シーン素材収集（非同期ジョブ） |
| POST | `/api/collect_scene` | 単一シーン素材再取得（同期） |
| POST | `/api/render_video` | 動画生成（非同期ジョブ） |
| GET | `/api/render_status/{job_id}` | ジョブ状態ポーリング |
| POST | `/api/upload_image` | 手動素材アップロード |
| GET | `/api/projects` | プロジェクト一覧 |
| GET | `/api/projects/{slug}` | プロジェクト詳細 |
| DELETE | `/api/projects/{slug}` | プロジェクト削除 |
| GET | `/api/health` | ヘルスチェック |
| GET | `/outputs/*` | 生成ファイルの静的配信 |
| GET | `/assets/*` | グローバル素材の静的配信 |

### 4.2 主要リクエスト/レスポンス

#### `POST /api/generate_script`
```json
// Request
{ "topic": "富士山", "context": "...", "genre": "trivia" }

// Response
{
  "title": "富士山の秘密",
  "description": "...",
  "bgm_keyword": "dramatic",
  "scenes": [
    {
      "id": 1, "duration": 4, "character": "zundamon",
      "narration": "富士山は...", "visual_query": "mount fuji japan",
      "media_type": "image", "image_prompt_en": "...", "video_prompt_en": "...",
      "overlay_text": "富士山", "overlay_image_keyword": "shock", "sound_effect": "pop"
    }
  ]
}
```

#### `POST /api/collect_assets`
```json
// Request
{ "title": "富士山の秘密", "bgm_keyword": "dramatic", "scenes": [...] }

// Response
{ "job_id": "uuid", "status": "pending", "message": "素材収集ジョブを開始しました。" }
```

#### `POST /api/collect_scene`
```json
// Request
{ "title": "富士山の秘密", "scene_id": 1, "visual_query": "mount fuji snow", "media_type": "image" }

// Response
{
  "scene_id": 1,
  "asset_url": "/outputs/slug/assets/scene_01.jpg",
  "provider": "Pexels", "photographer": "John Doe", "source_url": "...",
  "query": "mount fuji snow", "is_manual": false, "is_placeholder": false
}
```

#### `GET /api/render_status/{job_id}`
```json
// 進行中
{ "status": "processing", "message": "ナレーション音声を生成中...", "progress": 45 }

// 完了（collect_assets の場合）
{
  "status": "completed", "progress": 100,
  "result": {
    "status": "done", "project_slug": "slug",
    "assets": [
      { "scene_id": 1, "asset_url": "/outputs/.../scene_01.jpg",
        "provider": "Pexels", "is_manual": false, "is_placeholder": false, ... }
    ]
  }
}

// 完了（render_video の場合）
{
  "status": "completed", "progress": 100,
  "result": {
    "status": "done", "video_url": "/outputs/.../final.mp4",
    "project_slug": "slug",
    "sources": [{ "scene_id": 1, "query": "...", "provider": "Pexels", ... }]
  }
}
```

#### `POST /api/render_video`
```json
// Request
{
  "title": "富士山の秘密", "bgm_keyword": "dramatic",
  "engine": "voicevox",
  "skip_collect": true,
  "scenes": [...]
}

// Response
{ "job_id": "uuid", "status": "pending", "message": "Job started in background." }
```

---

## 5. データモデル

### 5.1 Scene フィールド定義

| フィールド | 型 | 説明 |
|-----------|-----|------|
| `id` | int | シーン番号（1始まり） |
| `duration` | int | 尺（秒）。実際はナレーション長に合わせて自動延長される |
| `character` | str | TTS キャラクター ID（`zundamon` / `metan` / `tsumugi`） |
| `narration` | str | ナレーションテキスト（日本語） |
| `visual_query` | str | ストック素材検索クエリ（英語短文） |
| `media_type` | str | `"image"` または `"video"` |
| `image_prompt_en` | str | AI 画像生成用プロンプト（Midjourney 等向け、参照用） |
| `video_prompt_en` | str | AI 動画生成用プロンプト（Kling AI / Runway 等向け、参照用） |
| `overlay_text` | str | 画面表示テロップ。`**text**` で強調色（黄色）になる |
| `overlay_image_keyword` | str | ポン出し透過画像のキーワード（`workspace/assets/overlays/` 参照） |
| `sound_effect` | str | SE キーワード（`audio_catalog.json` の `sound_effects` キー） |

### 5.2 プロジェクトデータ

各プロジェクトは `workspace/projects/<slug>/` 以下に保存される。

| ファイル/ディレクトリ | 内容 |
|---------------------|------|
| `script.json` | 生成・編集後の台本データ（Scene 配列含む） |
| `assets/scene_XX.jpg` | 自動取得した画像素材 |
| `assets/scene_XX.mp4` | 自動取得した動画素材 |
| `assets/scene_XX_manual.*` | 手動アップロード素材（自動取得より優先） |
| `assets/scene_XX_meta.json` | 素材メタデータ（provider・photographer・source_url 等） |
| `narration/scene_XX.wav` | VOICEVOX 生成音声 |
| `narration/scene_XX.mp3` | gTTS 生成音声 |
| `outputs/final.mp4` | 最終出力動画 |
| `sources.md` | 素材ソースレポート（Markdown） |

---

## 6. パイプライン詳細

### 6.1 素材収集（CollectorAgent）

プロバイダの優先順位（`media_type` 別）：

| media_type | 1st | 2nd | 3rd |
|------------|-----|-----|-----|
| `image` | Pexels | Unsplash | Pixabay |
| `video` | Pexels Video | Pexels Image（フォールバック）| Unsplash |

- すべて失敗した場合はグレーのプレースホルダー画像（1080×1920 / PIL 生成）を使用
- `scene_XX_manual.*` が存在する場合は API 検索をスキップ
- 並列処理: `ThreadPoolExecutor(max_workers=6)`

### 6.2 ナレーション生成（NarratorEngine）

| エンジン | 出力形式 | 特徴 |
|---------|---------|------|
| VOICEVOX | WAV | キャラクター指定有効・高品質・`localhost:50021` が必要 |
| gTTS | MP3 | 標準音声・外部 API 不要 |

- 再生速度: 1.35倍（VOICEVOX のみ）
- 並列処理: `ThreadPoolExecutor(max_workers=6)`

### 6.3 動画合成（EditorEngine）

- キャンバス: 1080×1920（YouTube Shorts 縦型）
- FPS: 15
- コーデック: libx264 / AAC

| 処理 | 内容 |
|------|------|
| 画像シーン | ブラー背景 + センターフィット + Ken Burns エフェクト（ランダム zoom/pan） |
| 動画シーン | リサイズ・クロップ、元の音声をミュート |
| テロップ | 太字白文字 + 黒縁取り、`**text**` 部分を黄色で描画 |
| オーバーレイ画像 | 右下配置（透過 PNG） |
| トランジション | クリップ間 0.5秒クロスフェード |
| グローバルタイトル | 冒頭 2 行タイトル（1行目: 白、2行目: 黄 + 黒縁） |
| BGM | `audio_catalog.json` でキーワード→ファイルをマッピング、15% 音量でループ |
| SE | シーン開始タイムコードに配置、80% 音量 |

---

## 7. 環境変数

| 変数名 | 必須 | 説明 |
|--------|------|------|
| `GEMINI_API_KEY` | 必須 | Google Gemini API キー |
| `PEXELS_API_KEY` | 推奨 | Pexels 素材検索（主要プロバイダ） |
| `UNSPLASH_API_KEY` | 任意 | Unsplash（フォールバック） |
| `PIXABAY_API_KEY` | 任意 | Pixabay（フォールバック） |
| `CORS_ORIGIN` | 本番必須 | フロントエンドの URL（Vercel 等） |
| `VITE_API_BASE` | 本番必須 | バックエンド URL（フロント側 `.env.local`） |

---

## 8. 起動方法

```bash
# バックエンド（uvicorn）
cd /path/to/WH_Youtube
.venv/bin/uvicorn server.app:app --host 127.0.0.1 --port 8000

# フロントエンド（開発）
cd frontend && npm run dev

# VOICEVOX（Docker）
cd voicevox && docker compose up -d
```

---

## 9. ジャンルテンプレート

`workspace/config/genre_templates.json` でジャンルごとのシステムプロンプト補足を定義。

| ジャンル ID | 内容 |
|-----------|------|
| `general` | 汎用 |
| `trivia` | 雑学・豆知識 |
| `history` | 歴史解説 |
| `science` | 科学解説 |
| `travel` | 旅行・観光地 |
| `food` | 食・料理 |
| その他 | `genre_templates.json` 参照 |

---

## 10. 制約・注意事項

- **ジョブ管理はインメモリ** (`jobs.py`): サーバー再起動でジョブ状態は消失する
- **Pexels の検索結果は 1 件目を採用**: ランキング・スコアリングなし
- **VOICEVOX は `localhost:50021` 固定**: Docker コンテナが起動している必要がある
- **動画生成時間**: シーン数・環境により 2〜8 分程度
- **手動素材の優先**: `scene_XX_manual.*` が存在する限り自動収集はスキップされる
- **`skip_collect: true` での動画生成**: 事前に素材収集（`/api/collect_assets`）を完了していることが前提

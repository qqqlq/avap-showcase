# AVAP — 青空文庫から YouTube Shorts を自動生成する Discord Bot

青空文庫の作品を選んで Discord でリアクションするだけで、AI が台本を書き、フリー素材を収集し、ナレーション音声付きの縦型動画（1080×1920）を生成する半自動パイプライン。

> **このリポジトリについて**
> ポートフォリオ目的で Discord Bot のコアモジュールを抜粋公開しています。
> サーバー（FastAPI）・フロントエンド（React/Vite）・動画合成エンジン（MoviePy）は非公開です。

---

## システム全体像

```
青空文庫 CSV
     │  Bot が定期提案（apscheduler）
     ▼
Discord スレッド
     │  ✅リアクション → 台本生成（Gemini Flash）
     │  💬メンション → 台本壁打ち（Claude Haiku）
     ▼
AVAP サーバー（FastAPI）
     ├── 素材収集  : Pexels / Unsplash / Pixabay（並列フォールバック）
     ├── ナレーション: VOICEVOX / gTTS
     └── 動画合成  : MoviePy（Ken Burns + リッチテロップ + BGM/SE）
     │
     ▼
Web UI（React/Vite）──→ YouTube 投稿（YouTube Data API v3 OAuth2）
```

---

## 技術ハイライト

### 1. Gemini structured output で型安全な台本生成

Pydantic スキーマを直接 `response_schema` に渡し、JSON スキーマの強制を Google AI SDK に委譲。台本は既存の `VideoScript` モデルと完全互換で生成される。

```python
response = client.models.generate_content(
    model=settings.script_model,
    contents=prompt,
    config=types.GenerateContentConfig(
        response_mime_type="application/json",
        response_schema=VideoScript,  # Pydantic モデル
    ),
)
```

### 2. 503 指数バックオフリトライ

Gemini の混雑時エラーを `15s → 40s → 90s` のウェイトでリトライ。最終失敗時はユーザーに日本語メッセージで `@bot 再生成` を案内する。

```python
_RETRY_DELAYS = [15, 40, 90]

for attempt, delay in enumerate(_RETRY_DELAYS + [None]):
    try:
        response = client.models.generate_content(...)
        break
    except Exception as e:
        if _is_unavailable(e) and delay is not None:
            await asyncio.sleep(delay)
            continue
        raise
```

### 3. Claude Haiku による二段リファイン

シーン単位（`refine_scene`）と全体（`refine_global`）の2モード。トークン超過を防ぐため、全体修正時は `narration` と `overlay_text` のみのコンパクトな入力を渡し、差分オブジェクトで受け取って上書き更新する。

```python
# 全体修正: 変更対象フィールドだけを渡す
compact_scenes = [
    {"id": s["id"], "narration": s.get("narration", ""), "overlay_text": s.get("overlay_text", "")}
    for s in scenes
]
# Claude の返答から id をキーに差分のみ適用
updated_map = {item["id"]: item for item in updated}
for scene in scenes:
    if scene["id"] in updated_map:
        scene["narration"] = updated_map[scene["id"]].get("narration", scene["narration"])
        scene["overlay_text"] = updated_map[scene["id"]].get("overlay_text", scene["overlay_text"])
```

### 4. 青空文庫 CSV の独自パース

公式配布 CSV（Shift_JIS・BOM 付き）をデコードし、著作権フラグで絞り込み、ルビ・注記タグをすべて除去したうえでキャッシュ管理。

```python
df = pd.read_csv(url, encoding="shift_jis_2004", dtype=str)
# ルビ・注記タグを除去
text = re.sub(r"《[^》]*》", "", text)          # ルビ
text = re.sub(r"［＃[^］]*］", "", text)        # 注記
```

### 5. Human-in-the-loop ワークフロー

AI が生成した台本は Discord スレッドに Embed で投稿され、メンションで逐次修正できる。「この部分だけ書き直して」「もっと短くして」といった自然文の指示をそのまま Claude に渡す。

---

## 使用技術

| レイヤー | 技術 |
|---------|------|
| LLM | Google Gemini 2.5 Flash（台本生成・あらすじ）、Claude Haiku 4.5（壁打ち） |
| Discord | discord.py 2.x（スラッシュコマンド・リアクション・スレッド） |
| 台本スキーマ | Pydantic v2 |
| 青空文庫 | pandas + requests + 独自ルビ除去 |
| DB | aiosqlite（スレッド状態管理） |
| スケジューラ | apscheduler |
| サーバー | FastAPI + uvicorn（非公開） |
| フロントエンド | React + Vite（非公開） |
| 動画合成 | MoviePy v2 + Pillow + FFmpeg（非公開） |
| TTS | VOICEVOX（Docker）/ gTTS（非公開） |
| 素材収集 | Pexels / Unsplash / Pixabay API（非公開） |
| YouTube 投稿 | YouTube Data API v3 OAuth2（非公開） |
| インフラ | 自宅 Ubuntu ミニ PC + Cloudflare Tunnel + Vercel |

---

## 環境変数

`.env.example` を参照。

---

## License

MIT

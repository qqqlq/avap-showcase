"""
青空文庫の全文テキストから VideoScript JSON を生成する。
既存 src/agents/planner.py の VideoScript Pydantic を再利用し、
既存パイプラインと完全互換の台本を保証する。
503 UNAVAILABLE（Gemini 混雑）は指数バックオフでリトライする。
"""
import asyncio
import json
import uuid
from pathlib import Path

from google import genai
from google.genai import types

from .aozora import Work
from .config import settings

# planner.py の Pydantic モデルを再利用
from src.agents.planner import VideoScript

_client = genai.Client(api_key=settings.gemini_api_key) if settings.gemini_api_key else genai.Client()

_PROMPT_TEMPLATE = (
    Path(__file__).parent / "prompts" / "script_from_fulltext.md"
).read_text(encoding="utf-8")

_CATALOG_PATH = Path("workspace/assets/audio_catalog.json")

# 503 リトライ設定（待機秒数）
_RETRY_DELAYS = [15, 40, 90]


def _load_audio_lists() -> tuple[list[str], list[str]]:
    if not _CATALOG_PATH.exists():
        return [], []
    catalog = json.loads(_CATALOG_PATH.read_text(encoding="utf-8"))
    return list(catalog.get("bgm", {}).keys()), list(catalog.get("se", {}).keys())


def _is_unavailable(e: Exception) -> bool:
    msg = str(e)
    return "503" in msg or "UNAVAILABLE" in msg or "high demand" in msg


async def generate_script(work: Work, fulltext: str, thread_id: int | None = None) -> dict:
    """
    全文から VideoScript を生成し dict で返す。
    503 エラー時は最大 3 回リトライする。
    """
    bgm_list, se_list = _load_audio_lists()
    prompt = _PROMPT_TEMPLATE.format(
        author=work.author,
        title=work.title,
        bgm_list=json.dumps(bgm_list, ensure_ascii=False),
        se_list=json.dumps(se_list, ensure_ascii=False),
        fulltext=fulltext[:40000],
    )

    last_err: Exception | None = None
    for attempt, delay in enumerate(_RETRY_DELAYS + [None]):
        try:
            response = _client.models.generate_content(
                model=settings.script_model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=VideoScript,
                ),
            )
            script = json.loads(response.text)
            break
        except Exception as e:
            last_err = e
            if _is_unavailable(e) and delay is not None:
                await asyncio.sleep(delay)
                continue
            raise
    else:
        raise RuntimeError(
            f"Gemini が混雑しています（{len(_RETRY_DELAYS)} 回リトライしましたが失敗）。"
            f"しばらく待ってから @bot 再生成 と送ってください。\n詳細: {last_err}"
        )

    from datetime import date
    short_hash = uuid.uuid4().hex[:8]
    date_str = date.today().strftime("%Y%m%d")
    script["project_slug"] = f"{work.author}_{work.title}_{date_str}_{short_hash}"
    script["discord_thread_id"] = thread_id
    return script

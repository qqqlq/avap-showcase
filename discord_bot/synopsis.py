"""
作品の本文から Discord 投稿用のあらすじ（200 字程度）を生成する。
"""
from google import genai

from .config import settings

_client = genai.Client(api_key=settings.gemini_api_key) if settings.gemini_api_key else genai.Client()


async def make_synopsis(fulltext: str, title: str, author: str, max_chars: int = 200) -> str:
    """全文から簡潔なあらすじを生成する。"""
    prompt = (
        f"以下は「{author}」の「{title}」の本文です。\n"
        f"この作品を知らない人にも伝わるよう、{max_chars}字以内で魅力的なあらすじを書いてください。\n"
        f"ネタバレは最小限に抑え、「読みたい・見たい」と思わせる文章にしてください。\n\n"
        f"【本文（冒頭）】\n{fulltext[:3000]}"
    )

    response = _client.models.generate_content(
        model=settings.synopsis_model,
        contents=prompt,
    )
    synopsis = response.text.strip()

    # max_chars を超えた場合は末尾を省略
    if len(synopsis) > max_chars:
        synopsis = synopsis[: max_chars - 1] + "…"
    return synopsis

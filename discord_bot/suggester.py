"""
候補プールから N 件の提案作品を選出する。
採用済み・直近提案済みは除外し、文字数フィルタを適用する。
"""
import random

from .aozora import Work, load_index
from .config import settings
from .state import is_adopted, recently_suggested_ids


async def pick_suggestions(
    n: int = 3,
    author_filter: str | None = None,
) -> list[Work]:
    """
    候補プールから最大 n 件を返す。
    author_filter を指定すると、その著者名を含む作品のみ対象にする。
    """
    all_works = await load_index()
    recent_ids = await recently_suggested_ids(limit=50)

    candidates: list[Work] = []
    for w in all_works:
        if author_filter and author_filter not in w.author:
            continue
        if await is_adopted(w.work_id):
            continue
        if w.work_id in recent_ids:
            continue
        candidates.append(w)

    # シャッフルして先頭 n 件を返す（文字数フィルタはあらすじ生成前に行うため暫定）
    random.shuffle(candidates)
    return candidates[:n]

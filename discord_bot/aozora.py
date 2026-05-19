"""
青空文庫からメタ情報・本文を取得する。
- 公式インデックス CSV をキャッシュし候補プールを構築
- 作品 ZIP を取得して Shift_JIS デコード、ルビ・注記を除去して本文のみ返す
"""
import csv
import io
import json
import re
import zipfile
from dataclasses import dataclass, asdict
from datetime import datetime, timezone, timedelta
from pathlib import Path

import httpx

from .config import settings

_INDEX_URL = (
    "https://www.aozora.gr.jp/index_pages/list_person_all_extended_utf8.zip"
)
_CACHE_TTL_DAYS = 7


@dataclass
class Work:
    work_id: str
    title: str
    author: str
    zip_url: str
    char_count: int = 0


# ── インデックス管理 ──────────────────────────────────────────────────────────

def _is_cache_fresh(path: Path) -> bool:
    if not path.exists():
        return False
    mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
    return datetime.now(timezone.utc) - mtime < timedelta(days=_CACHE_TTL_DAYS)


def _build_index_from_csv(csv_text: str, allowed_authors: list[str]) -> list[Work]:
    works: list[Work] = []
    reader = csv.DictReader(io.StringIO(csv_text))
    for row in reader:
        author = row.get("姓", "") + row.get("名", "")
        if allowed_authors and author not in allowed_authors:
            continue
        # 著作権フラグのキー名（パブリックドメインのみ対象）
        if row.get("作品著作権フラグ", "あり") != "なし":
            continue
        zip_url = row.get("テキストファイルURL", "")
        if not zip_url or not zip_url.endswith(".zip"):
            continue
        # 先頭カラムは BOM 付き "﻿作品ID" になる場合がある
        work_id = row.get("作品ID") or row.get("﻿作品ID", "")
        title = row.get("作品名", "")
        works.append(Work(work_id=work_id, title=title, author=author, zip_url=zip_url))
    return works


async def load_index(force_refresh: bool = False) -> list[Work]:
    """候補プールを返す。キャッシュが新鮮なら再取得しない。"""
    cache_path = settings.works_index_path
    cache_path.parent.mkdir(parents=True, exist_ok=True)

    if not force_refresh and _is_cache_fresh(cache_path):
        data = json.loads(cache_path.read_text(encoding="utf-8"))
        return [Work(**w) for w in data]

    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.get(_INDEX_URL)
        resp.raise_for_status()

    with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
        csv_filename = next(n for n in zf.namelist() if n.endswith(".csv"))
        csv_text = zf.read(csv_filename).decode("utf-8")

    works = _build_index_from_csv(csv_text, settings.authors_list)

    cache_path.write_text(
        json.dumps([asdict(w) for w in works], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return works


# ── 本文取得 ──────────────────────────────────────────────────────────────────

def _clean_text(raw: str) -> str:
    """ルビ・注記・底本情報・冒頭ヘッダを除去してプレーンテキストを返す。"""
    # ルビ: 《》内、｜《》形式
    text = re.sub(r"｜([^《]+)《[^》]+》", r"\1", raw)
    text = re.sub(r"《[^》]+》", "", text)
    # 注記: ［＃...］
    text = re.sub(r"［＃[^］]*］", "", text)
    # 傍点・外字: 〔〕
    text = re.sub(r"〔[^〕]*〕", "", text)
    # 底本情報（末尾の「底本：」以降を削除）
    text = re.sub(r"\n底本：.*$", "", text, flags=re.DOTALL)
    # 冒頭のヘッダ行（タイトル・作者・区切り線）を削除
    lines = text.splitlines()
    body_start = 0
    for i, line in enumerate(lines):
        if line.strip() in ("-" * 30, "－" * 30, "-------"):
            body_start = i + 1
            break
    text = "\n".join(lines[body_start:])
    # 連続空白行を 1 行に圧縮
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


async def fetch_fulltext(work: Work) -> str:
    """作品 ZIP を取得し、クリーン済み本文テキストを返す。"""
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.get(work.zip_url)
        resp.raise_for_status()

    with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
        txt_filename = next(
            (n for n in zf.namelist() if n.endswith(".txt")), None
        )
        if not txt_filename:
            raise ValueError(f"テキストファイルが見つかりません: {work.zip_url}")
        raw = zf.read(txt_filename).decode("shift_jis", errors="replace")

    return _clean_text(raw)


# ── 文字数カウント（インデックスキャッシュ更新用） ────────────────────────────

async def estimate_char_count(work: Work) -> int:
    """本文取得して文字数を返す（重い処理なので候補フィルタ前に呼ばない）。"""
    text = await fetch_fulltext(work)
    return len(text)

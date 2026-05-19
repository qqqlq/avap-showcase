"""
Discord スレッド内の壁打ち・台本部分修正。Claude Haiku 4.5 を使用する。
script.json を直接読み書きすることで Web UI と自動同期する。
"""
import json
import re
from dataclasses import dataclass
from pathlib import Path

import anthropic

from .config import settings

_client = anthropic.Anthropic(api_key=settings.anthropic_api_key) if settings.anthropic_api_key else None

_PROMPT_SCENE = (Path(__file__).parent / "prompts" / "refine_scene.md").read_text(encoding="utf-8")
_PROMPT_GLOBAL = (Path(__file__).parent / "prompts" / "refine_global.md").read_text(encoding="utf-8")

_CATALOG_PATH = Path("workspace/assets/audio_catalog.json")


def _load_se_list() -> list[str]:
    if not _CATALOG_PATH.exists():
        return []
    catalog = json.loads(_CATALOG_PATH.read_text(encoding="utf-8"))
    return list(catalog.get("se", {}).keys())


def _extract_json_object(text: str) -> dict:
    """テキストから JSON オブジェクト {} を抽出する。コードブロック対応。"""
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if m:
        return json.loads(m.group(1))
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if m:
        return json.loads(m.group())
    raise ValueError(f"Claude の返答から JSON を抽出できませんでした: {text[:200]}")


def _extract_json_array(text: str) -> list:
    """テキストから JSON 配列 [] を抽出する。コードブロック対応。"""
    m = re.search(r"```(?:json)?\s*(\[.*?\])\s*```", text, re.DOTALL)
    if m:
        return json.loads(m.group(1))
    m = re.search(r"\[.*\]", text, re.DOTALL)
    if m:
        return json.loads(m.group())
    raise ValueError(f"Claude の返答から JSON 配列を抽出できませんでした: {text[:200]}")


@dataclass
class RefineRequest:
    mode: str          # "scene" | "global" | "meta" | "render" | "script" | "regenerate"
    scene_id: int | None
    instruction: str


def parse_request(message: str) -> RefineRequest:
    msg = message.strip()

    if re.search(r"レンダリング|render", msg, re.IGNORECASE):
        return RefineRequest(mode="render", scene_id=None, instruction=msg)

    if re.search(r"再生成|もう一度|retry|regenerate", msg, re.IGNORECASE):
        return RefineRequest(mode="regenerate", scene_id=None, instruction=msg)

    if re.search(r"台本(を見せて|確認|表示)|/avap-script", msg, re.IGNORECASE):
        return RefineRequest(mode="script", scene_id=None, instruction=msg)

    m = re.search(r"シーン\s*(\d+)|scene\s*(\d+)", msg, re.IGNORECASE)
    if m:
        sid = int(m.group(1) or m.group(2))
        return RefineRequest(mode="scene", scene_id=sid, instruction=msg)

    return RefineRequest(mode="global", scene_id=None, instruction=msg)


def _script_path(slug: str) -> Path:
    return Path("workspace/projects") / slug / "script.json"


def _load_script(slug: str) -> dict:
    path = _script_path(slug)
    if not path.exists():
        raise FileNotFoundError(f"script.json が見つかりません: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def _save_script(slug: str, script: dict) -> None:
    path = _script_path(slug)
    path.write_text(json.dumps(script, ensure_ascii=False, indent=2), encoding="utf-8")


async def refine_scene(slug: str, scene_id: int, instruction: str) -> dict:
    """指定シーンのみ Claude で再生成し、script.json を更新して返す。"""
    if _client is None:
        raise RuntimeError("ANTHROPIC_API_KEY が設定されていません")

    script = _load_script(slug)
    scenes = script.get("scenes", [])
    target = next((s for s in scenes if s.get("id") == scene_id), None)
    if target is None:
        raise ValueError(f"シーン {scene_id} が見つかりません（全 {len(scenes)} シーン）")

    se_list = _load_se_list()
    prompt = _PROMPT_SCENE.format(
        title=script.get("title", ""),
        scene_id=scene_id,
        narration=target.get("narration", ""),
        overlay_text=target.get("overlay_text", ""),
        visual_query=target.get("visual_query", ""),
        sound_effect=target.get("sound_effect", ""),
        instruction=instruction,
        se_list=json.dumps(se_list, ensure_ascii=False),
    )

    message = _client.messages.create(
        model=settings.refine_model,
        max_tokens=1024,
        messages=[{"role": "user", "content": prompt}],
    )
    new_scene = _extract_json_object(message.content[0].text.strip())

    script["scenes"] = [new_scene if s.get("id") == scene_id else s for s in scenes]
    _save_script(slug, script)
    return script


async def refine_global(slug: str, instruction: str) -> dict:
    """
    全シーンの narration / overlay_text を Claude で書き直し script.json を更新して返す。
    シーン数が多い場合のトークン超過を防ぐため、変更フィールドのみ返すよう指示する。
    """
    if _client is None:
        raise RuntimeError("ANTHROPIC_API_KEY が設定されていません")

    script = _load_script(slug)
    scenes = script.get("scenes", [])

    # narration と overlay_text のみを含むコンパクトな入力を渡す
    compact_scenes = [
        {"id": s["id"], "narration": s.get("narration", ""), "overlay_text": s.get("overlay_text", "")}
        for s in scenes
    ]

    prompt = _PROMPT_GLOBAL.format(
        title=script.get("title", ""),
        scene_count=len(scenes),
        instruction=instruction,
        scenes_json=json.dumps(compact_scenes, ensure_ascii=False, indent=2),
    )

    message = _client.messages.create(
        model=settings.refine_model,
        max_tokens=8192,  # 全シーンの narration を書き直すため多めに確保
        messages=[{"role": "user", "content": prompt}],
    )
    text = message.content[0].text.strip()

    # stop_reason が max_tokens なら途中切れ
    if message.stop_reason == "max_tokens":
        raise ValueError("Claude の出力が最大トークン数を超えました。シーン単位で修正してください。")

    updated = _extract_json_array(text)

    # id をキーに narration と overlay_text だけ上書きする
    updated_map = {item["id"]: item for item in updated}
    for scene in scenes:
        sid = scene["id"]
        if sid in updated_map:
            scene["narration"] = updated_map[sid].get("narration", scene["narration"])
            scene["overlay_text"] = updated_map[sid].get("overlay_text", scene["overlay_text"])

    _save_script(slug, script)
    return script

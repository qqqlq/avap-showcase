"""
Discord Bot 本体。
Phase 1: 提案投稿・✅ 採用 → 台本生成 → AVAP 投入
Phase 2: スレッド作成・壁打ち (refine.py)
"""
import asyncio
import logging

import discord
from discord import app_commands

from .aozora import Work, load_index, fetch_fulltext
from .avap_client import submit_script, wait_for_completion, save_script_to_project, _slugify
from .config import settings
from .refine import parse_request, refine_scene, refine_global, _load_script
from .script_gen import generate_script
from .scheduler import setup_scheduler
from .state import (
    add_suggestion,
    get_suggestion_by_message,
    mark_adopted,
    update_suggestion_status,
    add_thread,
    get_thread,
    get_thread_by_slug,
    update_thread,
    init_db,
    list_threads,
)
from .suggester import pick_suggestions
from .synopsis import make_synopsis
from .thread_manager import (
    create_for_work,
    post_generating,
    post_script_summary,
    post_rendering_started,
    post_render_complete,
    post_error,
    _build_script_embed,
)

log = logging.getLogger(__name__)

_ADOPT_EMOJI = "✅"
_REJECT_EMOJI = "❌"
_RESHUFFLE_EMOJI = "🔄"


class AVAPBot(discord.Client):
    def __init__(self):
        intents = discord.Intents.default()
        intents.message_content = True
        intents.reactions = True
        super().__init__(intents=intents)
        self.tree = app_commands.CommandTree(self)

    async def setup_hook(self):
        await init_db()
        guild = discord.Object(id=settings.discord_guild_id)
        self.tree.copy_global_to(guild=guild)
        await self.tree.sync(guild=guild)
        setup_scheduler(self)
        log.info("Bot セットアップ完了")

    async def on_ready(self):
        log.info(f"ログイン: {self.user} (id: {self.user.id})")

    # ── リアクション処理 ──────────────────────────────────────────────────────

    async def on_raw_reaction_add(self, payload: discord.RawReactionActionEvent):
        if payload.user_id == self.user.id:
            return
        if payload.channel_id != settings.discord_channel_id:
            return

        emoji = str(payload.emoji)
        if emoji == _ADOPT_EMOJI:
            await self._handle_adopt(payload)
        elif emoji == _REJECT_EMOJI:
            await update_suggestion_status(payload.message_id, "rejected")
        elif emoji == _RESHUFFLE_EMOJI:
            channel = self.get_channel(payload.channel_id)
            if channel:
                await post_suggestions(self, channel, n=3)

    async def _handle_adopt(self, payload: discord.RawReactionActionEvent):
        suggestion = await get_suggestion_by_message(payload.message_id)
        if not suggestion or suggestion["status"] != "pending":
            return

        await update_suggestion_status(payload.message_id, "adopted")
        channel = self.get_channel(payload.channel_id)
        if channel is None:
            return

        msg = await channel.fetch_message(payload.message_id)
        work = Work(
            work_id=suggestion["work_id"],
            title=suggestion["title"],
            author=suggestion["author"],
            zip_url="",
        )

        # スレッド作成
        thread = await create_for_work(msg, slug="", author=work.author, title=work.title)
        await mark_adopted(work.work_id)

        asyncio.create_task(self._run_pipeline(thread, work))

    # ── パイプライン実行 ───────────────────────────────────────────────────────

    async def _run_pipeline(self, thread: discord.Thread, work: Work):
        # 最初に DB 登録する（失敗時も「再生成して」が動くように）
        tmp_slug = _slugify(f"{work.author}_{work.title}")
        await add_thread(
            thread_id=thread.id,
            slug=tmp_slug,
            work_id=work.work_id,
            author=work.author,
            title=work.title,
        )

        try:
            await post_generating(thread)

            # zip_url をインデックスから補完
            all_works = await load_index()
            matched = next((w for w in all_works if w.work_id == work.work_id), None)
            if matched:
                work = matched

            fulltext = await fetch_fulltext(work)
            script = await generate_script(work, fulltext, thread_id=thread.id)
            slug = _slugify(script.get("title", "untitled"))
            script["discord_thread_id"] = thread.id

            save_script_to_project(script)
            await update_thread(thread.id, slug=slug, status="ready")
            await post_script_summary(thread, script, slug)

        except Exception as e:
            log.exception("パイプライン実行エラー")
            await update_thread(thread.id, status="error")
            await post_error(thread, str(e))

    # ── スレッド内メッセージ処理 ──────────────────────────────────────────────

    async def on_message(self, message: discord.Message):
        if message.author.id == self.user.id:
            return
        if not isinstance(message.channel, discord.Thread):
            return

        thread = message.channel
        thread_data = await get_thread(thread.id)
        # Bot が管理するスレッドでなければ無視
        if not thread_data:
            return

        slug = thread_data["slug"]
        # メンション部分を除去してクリーンな指示文を取得（@メンションは任意）
        instruction = message.content.replace(f"<@{self.user.id}>", "").strip()
        req = parse_request(instruction)

        if req.mode == "render":
            await self._handle_render(thread, thread_data)

        elif req.mode == "regenerate":
            await self._handle_regenerate(thread, thread_data)

        elif req.mode == "script":
            await self._handle_show_script(thread, slug)

        elif req.mode == "scene":
            await self._handle_refine_scene(thread, slug, req.scene_id, instruction)

        elif req.mode == "global":
            await self._handle_refine_global(thread, slug, instruction)

    async def _handle_regenerate(self, thread: discord.Thread, thread_data: dict):
        """台本生成を再試行する（Gemini 503 エラー後などに使用）。"""
        work = Work(
            work_id=thread_data["work_id"],
            title=thread_data["title"],
            author=thread_data["author"],
            zip_url="",
        )
        await thread.send("⏳ 台本生成を再試行します…")
        asyncio.create_task(self._run_pipeline(thread, work))

    async def _handle_render(self, thread: discord.Thread, thread_data: dict):
        slug = thread_data["slug"]
        try:
            script = _load_script(slug)
        except FileNotFoundError:
            await post_error(thread, f"script.json が見つかりません（slug: {slug}）")
            return

        try:
            job_id = await submit_script(script)
            await update_thread(thread.id, job_id=job_id, status="rendering")
            await post_rendering_started(thread, job_id)

            asyncio.create_task(self._wait_render(thread, slug, job_id))
        except Exception as e:
            log.exception("レンダリング投入エラー")
            await post_error(thread, str(e))

    async def _wait_render(self, thread: discord.Thread, slug: str, job_id: str):
        try:
            result = await wait_for_completion(job_id)
            await update_thread(thread.id, status="rendered")
            await post_render_complete(thread, result.slug or slug)
        except Exception as e:
            log.exception("レンダリング待機エラー")
            await update_thread(thread.id, status="error")
            await post_error(thread, str(e))

    async def _handle_show_script(self, thread: discord.Thread, slug: str):
        try:
            script = _load_script(slug)
        except FileNotFoundError:
            await post_error(thread, f"script.json が見つかりません（slug: {slug}）")
            return
        webui_url = f"{settings.webui_base}/projects/{slug}"
        embeds = _build_script_embed(script, webui_url)
        await thread.send("📄 **現在の台本:**", embeds=embeds[:1])
        for embed in embeds[1:]:
            await thread.send(embeds=[embed])

    async def _handle_refine_scene(
        self, thread: discord.Thread, slug: str, scene_id: int, instruction: str
    ):
        await thread.send(f"⏳ シーン {scene_id} を修正中…")
        try:
            script = await refine_scene(slug, scene_id, instruction)
            webui_url = f"{settings.webui_base}/projects/{slug}"
            await thread.send(
                f"✅ **シーン {scene_id} を更新しました。**\n"
                f"[最新の台本を確認する]({webui_url})\n"
                f"他に修正がなければ `@{self.user.name} レンダリング` で動画生成できます。"
            )
        except Exception as e:
            log.exception("シーン修正エラー")
            await post_error(thread, str(e))

    async def _handle_refine_global(
        self, thread: discord.Thread, slug: str, instruction: str
    ):
        await thread.send("⏳ 全シーンを調整中…（少し時間がかかります）")
        try:
            script = await refine_global(slug, instruction)
            webui_url = f"{settings.webui_base}/projects/{slug}"
            await thread.send(
                f"✅ **全シーンを更新しました。**\n"
                f"[最新の台本を確認する]({webui_url})"
            )
        except Exception as e:
            log.exception("全体修正エラー")
            await post_error(thread, str(e))


bot = AVAPBot()


# ── スラッシュコマンド ────────────────────────────────────────────────────────

@bot.tree.command(name="avap-suggest", description="作品候補を提案します")
@app_commands.describe(n="提案件数 (1-5)", author="著者名フィルター (例: 芥川龍之介)")
async def cmd_suggest(interaction: discord.Interaction, n: int = 3, author: str = ""):
    await interaction.response.defer()
    channel = interaction.channel
    picks = await pick_suggestions(n=min(n, 5), author_filter=author or None)
    if not picks:
        await interaction.followup.send("条件に合う候補が見つかりませんでした。")
        return
    for work in picks:
        await _post_single_suggestion(bot, channel, work)
    await interaction.followup.send(f"{len(picks)} 件提案しました。✅ で採用、❌ で却下できます。")


@bot.tree.command(name="avap-pick", description="作品を手動指定して台本生成します")
@app_commands.describe(title="作品タイトル", author="著者名")
async def cmd_pick(interaction: discord.Interaction, title: str, author: str = ""):
    await interaction.response.defer()
    all_works = await load_index()
    matched = [
        w for w in all_works
        if title in w.title and (not author or author in w.author)
    ]
    if not matched:
        await interaction.followup.send(f"「{title}」が見つかりませんでした。")
        return

    work = matched[0]
    channel = interaction.channel

    # 仮メッセージを投稿してスレッドの起点にする
    msg = await channel.send(
        f"📖 **{work.author}「{work.title}」**（手動指定）\n✅ 採用しました。台本を生成します…"
    )
    thread = await create_for_work(msg, slug="", author=work.author, title=work.title)
    await mark_adopted(work.work_id)
    await interaction.followup.send("スレッドで処理を開始しました。")
    asyncio.create_task(bot._run_pipeline(thread, work))


@bot.tree.command(name="avap-list", description="過去の採用作品一覧を表示します")
async def cmd_list(interaction: discord.Interaction):
    threads = await list_threads(limit=10)
    if not threads:
        await interaction.response.send_message("まだ採用された作品はありません。")
        return
    lines = [
        f"**{i+1}.** {t['author']}「{t['title']}」— `{t['status']}`"
        for i, t in enumerate(threads)
    ]
    await interaction.response.send_message("\n".join(lines))


@bot.tree.command(name="avap-status", description="直近ジョブのステータスを確認します")
async def cmd_status(interaction: discord.Interaction):
    threads = await list_threads(limit=3)
    if not threads:
        await interaction.response.send_message("ジョブ履歴がありません。")
        return
    lines = [
        f"**{t['author']}「{t['title']}」** — `{t['status']}`"
        + (f"\njob_id: `{t['job_id']}`" if t.get("job_id") else "")
        for t in threads
    ]
    await interaction.response.send_message("\n\n".join(lines))


# ── 提案投稿ヘルパ ────────────────────────────────────────────────────────────

async def _post_single_suggestion(client: discord.Client, channel, work: Work):
    try:
        fulltext = await fetch_fulltext(work)
        char_count = len(fulltext)
    except Exception:
        fulltext = ""
        char_count = 0

    synopsis = ""
    if fulltext:
        try:
            synopsis = await make_synopsis(fulltext, work.title, work.author)
        except Exception:
            synopsis = "（あらすじ生成に失敗しました）"

    content = (
        f"📖 **{work.author}「{work.title}」**\n"
        f"{synopsis}\n"
        f"文字数: 約 {char_count:,} 字\n\n"
        f"✅ 採用 ／ ❌ 却下 ／ 🔄 再抽選"
    )
    msg = await channel.send(content)
    await msg.add_reaction(_ADOPT_EMOJI)
    await msg.add_reaction(_REJECT_EMOJI)
    await msg.add_reaction(_RESHUFFLE_EMOJI)

    await add_suggestion(
        message_id=msg.id,
        channel_id=channel.id,
        work_id=work.work_id,
        author=work.author,
        title=work.title,
    )


async def post_suggestions(client: discord.Client, channel, n: int = 3):
    picks = await pick_suggestions(n=n)
    if not picks:
        await channel.send("提案できる候補が見つかりませんでした。")
        return
    for work in picks:
        await _post_single_suggestion(client, channel, work)

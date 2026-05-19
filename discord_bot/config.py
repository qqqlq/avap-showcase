"""
Bot 全体の設定。環境変数を pydantic-settings で一元管理する。
"""
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Discord
    discord_bot_token: str
    discord_guild_id: int
    discord_channel_id: int

    # AVAP 連携
    avap_api_base: str = "http://127.0.0.1:8000"
    avap_tts_engine: str = "voicevox"
    webui_base: str = "http://localhost:5173"

    # Gemini
    gemini_api_key: str = ""
    script_model: str = "gemini-2.5-flash"
    synopsis_model: str = "gemini-2.5-flash"

    # Anthropic (Claude Haiku — 台本壁打ち)
    anthropic_api_key: str = ""
    refine_model: str = "claude-haiku-4-5-20251001"

    # 候補選定
    allowed_authors: str = "芥川龍之介,太宰治,夏目漱石,宮沢賢治,樋口一葉,中島敦"
    min_chars: int = 1000
    max_chars: int = 30000

    # スケジュール（空欄で定期投稿無効）
    cron_daily_suggest: str = ""

    # パス
    workspace_bot_dir: Path = Path("workspace/discord_bot")

    @property
    def authors_list(self) -> list[str]:
        return [a.strip() for a in self.allowed_authors.split(",") if a.strip()]

    @property
    def state_db_path(self) -> Path:
        return self.workspace_bot_dir / "state.db"

    @property
    def works_index_path(self) -> Path:
        return self.workspace_bot_dir / "works_index.json"


settings = Settings()

"""Чтение настроек из .env и переменных окружения."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from storage import DEFAULT_TEXT

BASE_DIR = Path(__file__).resolve().parent


def load_dotenv(path: Path | None = None) -> None:
    path = path or BASE_DIR / ".env"
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


@dataclass(frozen=True)
class Config:
    token: str
    owner_id: int | None
    db_path: Path
    default_text: str


@dataclass(frozen=True)
class UserbotConfig:
    """Настройки варианта, который работает от твоего личного аккаунта."""

    api_id: int
    api_hash: str
    session: Path
    db_path: Path
    default_text: str


def load_config() -> Config:
    load_dotenv()
    token = os.environ.get("BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit(
            "Не задан BOT_TOKEN. Скопируй .env.example в .env и вставь токен от @BotFather."
        )
    owner_raw = os.environ.get("OWNER_ID", "").strip()
    return Config(
        token=token,
        owner_id=int(owner_raw) if owner_raw.isdigit() else None,
        db_path=Path(os.environ.get("DB_PATH", BASE_DIR / "data" / "bot.sqlite3")),
        default_text=os.environ.get("DEFAULT_TEXT", DEFAULT_TEXT),
    )


def load_userbot_config() -> UserbotConfig:
    load_dotenv()
    api_id = os.environ.get("API_ID", "").strip()
    api_hash = os.environ.get("API_HASH", "").strip()
    if not api_id.isdigit() or not api_hash:
        raise SystemExit(
            "Не заданы API_ID и API_HASH. Получи их на https://my.telegram.org "
            "(API development tools) и впиши в .env."
        )
    return UserbotConfig(
        api_id=int(api_id),
        api_hash=api_hash,
        session=Path(os.environ.get("SESSION_PATH", BASE_DIR / "data" / "account")),
        db_path=Path(os.environ.get("DB_PATH", BASE_DIR / "data" / "bot.sqlite3")),
        default_text=os.environ.get("DEFAULT_TEXT", DEFAULT_TEXT),
    )

"""Хранилище настроек и состояния чатов в SQLite."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path

from logic import MODE_ALL

DEFAULT_TEXT = "Пользователь занят, прошу оставьте сообщение."
DEFAULT_COOLDOWN_MIN = 60
DEFAULT_QUIET_MIN = 30


@dataclass(frozen=True)
class Target:
    user_id: int | None
    username: str | None
    title: str | None

    def label(self) -> str:
        parts = []
        if self.username:
            parts.append("@" + self.username)
        if self.user_id:
            parts.append(f"id {self.user_id}")
        if self.title and self.title not in parts:
            parts.append(self.title)
        return " / ".join(parts) if parts else "?"


def normalize_username(value: str) -> str:
    return value.strip().lstrip("@").lower()


class Store:
    def __init__(self, path: str | Path, default_text: str = DEFAULT_TEXT) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self._migrate()
        self._seed(default_text)

    def _migrate(self) -> None:
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS targets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER UNIQUE,
                username TEXT UNIQUE,
                title TEXT
            );
            CREATE TABLE IF NOT EXISTS chats (
                chat_id INTEGER PRIMARY KEY,
                last_reply_ts REAL,
                owner_last_ts REAL
            );
            """
        )
        self.db.commit()

    def _seed(self, default_text: str) -> None:
        defaults = {
            "enabled": "1",
            "mode": MODE_ALL,
            "text": default_text,
            "cooldown_min": str(DEFAULT_COOLDOWN_MIN),
            "quiet_min": str(DEFAULT_QUIET_MIN),
        }
        for key, value in defaults.items():
            self.db.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (key, value)
            )
        self.db.commit()

    # --- настройки ---

    def get(self, key: str, default: str | None = None) -> str | None:
        row = self.db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default

    def set(self, key: str, value: str) -> None:
        self.db.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        self.db.commit()

    @property
    def enabled(self) -> bool:
        return self.get("enabled") == "1"

    @enabled.setter
    def enabled(self, value: bool) -> None:
        self.set("enabled", "1" if value else "0")

    @property
    def mode(self) -> str:
        return self.get("mode") or MODE_ALL

    @mode.setter
    def mode(self, value: str) -> None:
        self.set("mode", value)

    @property
    def text(self) -> str:
        return self.get("text") or DEFAULT_TEXT

    @text.setter
    def text(self, value: str) -> None:
        self.set("text", value)

    @property
    def cooldown_min(self) -> int:
        return int(self.get("cooldown_min") or DEFAULT_COOLDOWN_MIN)

    @cooldown_min.setter
    def cooldown_min(self, value: int) -> None:
        self.set("cooldown_min", str(value))

    @property
    def quiet_min(self) -> int:
        return int(self.get("quiet_min") or DEFAULT_QUIET_MIN)

    @quiet_min.setter
    def quiet_min(self, value: int) -> None:
        self.set("quiet_min", str(value))

    @property
    def owner_id(self) -> int | None:
        value = self.get("owner_id")
        return int(value) if value else None

    @owner_id.setter
    def owner_id(self, value: int) -> None:
        self.set("owner_id", str(value))

    # --- список людей ---

    def add_target(
        self,
        *,
        user_id: int | None = None,
        username: str | None = None,
        title: str | None = None,
    ) -> bool:
        if user_id is None and not username:
            return False
        username = normalize_username(username) if username else None
        existing = self._find(user_id, username)
        if existing is not None:
            # Дополняем запись тем, что узнали нового (например, id к @нику).
            self.db.execute(
                "UPDATE targets SET user_id = COALESCE(?, user_id), "
                "username = COALESCE(?, username), title = COALESCE(?, title) WHERE id = ?",
                (user_id, username, title, existing["id"]),
            )
            self.db.commit()
            return False
        self.db.execute(
            "INSERT INTO targets (user_id, username, title) VALUES (?, ?, ?)",
            (user_id, username, title),
        )
        self.db.commit()
        return True

    def remove_target(self, *, user_id: int | None = None, username: str | None = None) -> bool:
        username = normalize_username(username) if username else None
        row = self._find(user_id, username)
        if row is None:
            return False
        self.db.execute("DELETE FROM targets WHERE id = ?", (row["id"],))
        self.db.commit()
        return True

    def list_targets(self) -> list[Target]:
        rows = self.db.execute(
            "SELECT user_id, username, title FROM targets ORDER BY id"
        ).fetchall()
        return [Target(r["user_id"], r["username"], r["title"]) for r in rows]

    def matches(self, user_id: int | None, username: str | None) -> bool:
        return self._find(user_id, normalize_username(username) if username else None) is not None

    def _find(self, user_id: int | None, username: str | None) -> sqlite3.Row | None:
        if user_id is not None:
            row = self.db.execute(
                "SELECT * FROM targets WHERE user_id = ?", (user_id,)
            ).fetchone()
            if row:
                return row
        if username:
            return self.db.execute(
                "SELECT * FROM targets WHERE username = ?", (username,)
            ).fetchone()
        return None

    # --- состояние чатов ---

    def chat_state(self, chat_id: int) -> tuple[float | None, float | None]:
        row = self.db.execute(
            "SELECT last_reply_ts, owner_last_ts FROM chats WHERE chat_id = ?", (chat_id,)
        ).fetchone()
        if row is None:
            return None, None
        return row["last_reply_ts"], row["owner_last_ts"]

    def mark_reply(self, chat_id: int, ts: float) -> None:
        self._touch(chat_id, "last_reply_ts", ts)

    def mark_owner_activity(self, chat_id: int, ts: float) -> None:
        self._touch(chat_id, "owner_last_ts", ts)

    def _touch(self, chat_id: int, column: str, ts: float) -> None:
        self.db.execute(
            f"INSERT INTO chats (chat_id, {column}) VALUES (?, ?) "
            f"ON CONFLICT(chat_id) DO UPDATE SET {column} = excluded.{column}",
            (chat_id, ts),
        )
        self.db.commit()

    def reset_cooldowns(self) -> None:
        self.db.execute("UPDATE chats SET last_reply_ts = NULL")
        self.db.commit()

    def close(self) -> None:
        self.db.close()

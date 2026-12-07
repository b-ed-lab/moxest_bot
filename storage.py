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


@dataclass(frozen=True)
class SavedMessage:
    msg_id: int
    chat_id: int
    sender: str | None
    text: str | None
    media: str | None
    file_path: str | None
    ts: float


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
            CREATE TABLE IF NOT EXISTS messages (
                msg_id INTEGER NOT NULL,
                chat_id INTEGER NOT NULL,
                sender TEXT,
                text TEXT,
                media TEXT,
                file_path TEXT,
                ts REAL NOT NULL,
                PRIMARY KEY (chat_id, msg_id)
            );
            CREATE INDEX IF NOT EXISTS messages_msg_id ON messages (msg_id);
            CREATE INDEX IF NOT EXISTS messages_ts ON messages (ts);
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
            "antidelete": "1",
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
    def busy_until(self) -> float | None:
        value = self.get("busy_until")
        return float(value) if value else None

    @busy_until.setter
    def busy_until(self, value: float | None) -> None:
        if value is None:
            self.db.execute("DELETE FROM settings WHERE key = 'busy_until'")
            self.db.commit()
        else:
            self.set("busy_until", repr(float(value)))

    def is_on(self, now: float) -> bool:
        """Включены ли автоответы с учётом временного режима /busy."""
        until = self.busy_until
        return self.enabled and (until is None or now < until)

    def expire_busy(self, now: float) -> bool:
        """Выключает автоответы, если время /busy вышло. True — только что выключили."""
        until = self.busy_until
        if until is None or now < until:
            return False
        self.busy_until = None
        self.enabled = False
        return True

    @property
    def antidelete(self) -> bool:
        return self.get("antidelete", "1") == "1"

    @antidelete.setter
    def antidelete(self, value: bool) -> None:
        self.set("antidelete", "1" if value else "0")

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

    # --- копии входящих сообщений (для удалённых) ---

    def save_message(
        self,
        *,
        msg_id: int,
        chat_id: int,
        ts: float,
        sender: str | None = None,
        text: str | None = None,
        media: str | None = None,
        file_path: str | None = None,
    ) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO messages "
            "(msg_id, chat_id, sender, text, media, file_path, ts) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (msg_id, chat_id, sender, text, media, file_path, ts),
        )
        self.db.commit()

    def pop_messages(self, msg_ids: list[int]) -> list[SavedMessage]:
        """Достаёт сохранённые сообщения по id и забывает их."""
        if not msg_ids:
            return []
        placeholders = ",".join("?" * len(msg_ids))
        rows = self.db.execute(
            f"SELECT * FROM messages WHERE msg_id IN ({placeholders}) ORDER BY ts", msg_ids
        ).fetchall()
        self.db.execute(f"DELETE FROM messages WHERE msg_id IN ({placeholders})", msg_ids)
        self.db.commit()
        return [
            SavedMessage(
                r["msg_id"], r["chat_id"], r["sender"], r["text"], r["media"], r["file_path"], r["ts"]
            )
            for r in rows
        ]

    def prune_messages(self, older_than: float) -> list[str]:
        """Удаляет старые копии. Возвращает пути файлов, которые больше не нужны."""
        paths = [
            r["file_path"]
            for r in self.db.execute(
                "SELECT file_path FROM messages WHERE ts < ? AND file_path IS NOT NULL",
                (older_than,),
            )
        ]
        self.db.execute("DELETE FROM messages WHERE ts < ?", (older_than,))
        self.db.commit()
        return paths

    def close(self) -> None:
        self.db.close()

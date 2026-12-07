"""Проверка автоответчика, который работает от личного аккаунта (без Premium)."""

from __future__ import annotations

import pytest

from logic import MODE_EXCEPT, MODE_ONLY
from storage import Store
from telethon.errors import FloodWaitError

from userbot import (
    SPAM_DEFAULT,
    SPAM_MAX,
    TELEGRAM_SERVICE_ID,
    AutoResponder,
    burst,
    control_answer,
    parse_spam,
)

FRIEND_ID = 2002
STRANGER_ID = 3003


class FakeSender:
    def __init__(self) -> None:
        self.sent: list[tuple[int, str]] = []
        self.next_id = 100

    async def __call__(self, chat_id: int, text: str) -> int:
        self.sent.append((chat_id, text))
        self.next_id += 1
        return self.next_id


@pytest.fixture()
def responder(tmp_path):
    store = Store(tmp_path / "db.sqlite3", default_text="Занят")
    sender = FakeSender()
    yield AutoResponder(store, sender), store, sender
    store.close()


@pytest.mark.asyncio
async def test_replies_to_a_stranger_in_mode_all(responder):
    auto, store, sender = responder
    assert await auto.handle_incoming(chat_id=STRANGER_ID, sender_id=STRANGER_ID) is True
    assert sender.sent == [(STRANGER_ID, "Занят")]


@pytest.mark.asyncio
async def test_only_mode_answers_the_friend_by_username(responder):
    auto, store, sender = responder
    store.mode = MODE_ONLY
    store.add_target(username="podruga")

    assert await auto.handle_incoming(chat_id=STRANGER_ID, sender_id=STRANGER_ID) is False
    assert (
        await auto.handle_incoming(
            chat_id=FRIEND_ID, sender_id=FRIEND_ID, username="Podruga"
        )
        is True
    )
    assert sender.sent == [(FRIEND_ID, "Занят")]


@pytest.mark.asyncio
async def test_except_mode_skips_the_listed_person(responder):
    auto, store, sender = responder
    store.mode = MODE_EXCEPT
    store.add_target(user_id=FRIEND_ID)

    assert await auto.handle_incoming(chat_id=FRIEND_ID, sender_id=FRIEND_ID) is False
    assert await auto.handle_incoming(chat_id=STRANGER_ID, sender_id=STRANGER_ID) is True


@pytest.mark.asyncio
async def test_cooldown_limits_repeated_replies(responder):
    auto, store, sender = responder
    await auto.handle_incoming(chat_id=STRANGER_ID, sender_id=STRANGER_ID, now=1000.0)
    await auto.handle_incoming(chat_id=STRANGER_ID, sender_id=STRANGER_ID, now=1300.0)
    assert len(sender.sent) == 1

    await auto.handle_incoming(chat_id=STRANGER_ID, sender_id=STRANGER_ID, now=1000.0 + 4000)
    assert len(sender.sent) == 2


@pytest.mark.asyncio
async def test_bots_and_telegram_service_are_ignored(responder):
    auto, store, sender = responder
    assert await auto.handle_incoming(chat_id=1, sender_id=1, is_bot=True) is False
    assert (
        await auto.handle_incoming(chat_id=TELEGRAM_SERVICE_ID, sender_id=TELEGRAM_SERVICE_ID)
        is False
    )
    assert sender.sent == []


@pytest.mark.asyncio
async def test_manual_reply_pauses_the_chat(responder):
    auto, store, sender = responder
    auto.handle_own_message(chat_id=FRIEND_ID, message_id=5, now=1000.0)
    assert (
        await auto.handle_incoming(chat_id=FRIEND_ID, sender_id=FRIEND_ID, now=1060.0) is False
    )


@pytest.mark.asyncio
async def test_own_autoreply_does_not_count_as_manual_activity(responder):
    auto, store, sender = responder
    store.cooldown_min = 0
    await auto.handle_incoming(chat_id=FRIEND_ID, sender_id=FRIEND_ID, now=1000.0)
    sent_message_id = sender.next_id

    auto.handle_own_message(chat_id=FRIEND_ID, message_id=sent_message_id, now=1001.0)
    assert await auto.handle_incoming(chat_id=FRIEND_ID, sender_id=FRIEND_ID, now=1002.0) is True
    assert len(sender.sent) == 2


def test_handlers_register_on_a_real_telethon_client(tmp_path):
    """Клиент создаётся без сети, но регистрация обработчиков проверяется по-настоящему."""
    from telethon import TelegramClient

    from userbot import register_handlers

    store = Store(tmp_path / "db.sqlite3")
    client = TelegramClient(str(tmp_path / "session"), 12345, "0" * 32)
    register_handlers(client, store, AutoResponder(store, FakeSender()), me_id=1)
    assert len(client.list_event_handlers()) == 3
    store.close()


def test_control_chat_only_reacts_to_commands(tmp_path):
    store = Store(tmp_path / "db.sqlite3")
    assert control_answer(store, "заметка самому себе") is None
    assert control_answer(store, "/off") == "Автоответы выключены."
    assert store.enabled is False
    assert control_answer(store, "/чтотонепонятное").startswith("Не понял команду")
    store.close()


def test_parse_spam():
    assert parse_spam("/spam 7") == (7, "")
    assert parse_spam("/SPAM") == (SPAM_DEFAULT, "")
    assert parse_spam("/spam 1000") == (SPAM_MAX, "")
    assert parse_spam("/spam 0") == (1, "")
    assert parse_spam("/spam 5 я люблю тебя") == (5, "я люблю тебя")
    assert parse_spam("/spam ааа") == (SPAM_DEFAULT, "ааа")
    assert parse_spam("/spamm 5") is None
    assert parse_spam("привет") is None


@pytest.mark.asyncio
async def test_burst_sends_count_times_and_waits_out_short_flood():
    calls: list[int] = []
    pauses: list[float] = []

    async def send_one() -> None:
        calls.append(1)
        if len(calls) == 2:
            raise FloodWaitError(request=None, capture=3)

    async def sleep(sec: float) -> None:
        pauses.append(sec)

    assert await burst(send_one, 3, delay=0.5, sleep=sleep) == 3
    assert len(calls) == 4
    assert pauses == [0.5, 3, 0.5]


@pytest.mark.asyncio
async def test_burst_stops_on_long_flood_wait():
    async def send_one() -> None:
        raise FloodWaitError(request=None, capture=600)

    async def sleep(sec: float) -> None:
        raise AssertionError("не должен ждать 10 минут")

    assert await burst(send_one, 5, sleep=sleep) == 0

def test_format_deleted_message():
    from storage import SavedMessage
    from userbot import format_deleted

    text = format_deleted(SavedMessage(1, 5, "Аня (@anya)", "секрет", "фото", None, 0.0))
    assert text.startswith("Аня (@anya) удалил(а) сообщение от ")
    assert "[фото]" in text and text.endswith("секрет")